"""Vision-model clients: multi-provider BYOK, plus a mock.

Providers (--provider / REC2SOP_PROVIDER):
  bailian (default)  Alibaba DashScope, OpenAI-compatible
  openai             api.openai.com
  anthropic          Claude via the native Messages API (not OpenAI-shaped)
  gemini             Google AI via its OpenAI-compatible endpoint
  openrouter         openrouter.ai (many vision models behind one key)
  ollama             local Ollama, no key, fully offline
  custom             any OpenAI-compatible endpoint (set base URL + model)

Env vars (never hardcode keys):
  REC2SOP_PROVIDER  provider name above
  REC2SOP_API_KEY   your key (wins over provider-specific vars below)
  REC2SOP_BASE_URL  override the provider's endpoint
  REC2SOP_MODEL     override the provider's default model
Provider-specific key vars are honoured when that provider is selected:
  DASHSCOPE_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY /
  GEMINI_API_KEY (or GOOGLE_API_KEY) / OPENROUTER_API_KEY

No static key (corporate SSO, signed requests, a credential broker)?
Set REC2SOP_AUTH_HOOK=module:function to your own local callable. It
receives the urllib Request before sending and may mutate it (e.g.
inject an Authorization header); it may also return a callable
``read_response(resp) -> dict`` to parse the response itself, or
return None for default JSON parsing. The hook is your own code,
loaded only when the env var is set — same trust rule as plugins.
"""
from __future__ import annotations
import base64
import json
import io
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .i18n import normalize_lang, strings


# Transient failures worth one more try: rate limits and server-side
# hiccups. 4xx like 400/401/403 will fail identically on retry, so
# they surface immediately with the endpoint's own message.
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}

# Per-request timeout. 300s x 3 attempts meant a hung provider
# could stall a run ~15 minutes in silence; urllib's blocking read
# has no progress callback to heartbeat on, so the bound itself is
# the fix. 120s is still generous for a multi-image vision call;
# worst case is now ~6 minutes plus backoff.
VISION_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    default_model: str
    key_envs: tuple[str, ...] = ()
    protocol: str = "openai"  # openai | anthropic
    needs_key: bool = True


PROVIDERS: dict[str, Provider] = {
    "bailian": Provider(
        "bailian", "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen3-vl-plus", ("DASHSCOPE_API_KEY",)),
    "openai": Provider(
        "openai", "https://api.openai.com/v1", "gpt-4o",
        ("OPENAI_API_KEY",)),
    "anthropic": Provider(
        "anthropic", "https://api.anthropic.com/v1",
        "claude-sonnet-4-5", ("ANTHROPIC_API_KEY",), protocol="anthropic"),
    "gemini": Provider(
        "gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.5-flash", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "openrouter": Provider(
        "openrouter", "https://openrouter.ai/api/v1", "openai/gpt-4o-mini",
        ("OPENROUTER_API_KEY",)),
    "ollama": Provider(
        "ollama", "http://localhost:11434/v1", "qwen2.5-vl",
        needs_key=False),
    # No preset endpoint/model: custom means "the endpoint you
    # configure". Defaulting to DashScope here silently sent frames
    # to Bailian for users who thought they were on their own
    # endpoint; VisionClient now errors when unconfigured.
    "custom": Provider("custom", "", ""),
}
# Public choices (CLI --provider).
PROVIDER_NAMES = tuple(PROVIDERS)


def resolve_provider(name: str | None) -> Provider:
    # Strip: a copy-pasted " bailian " in REC2SOP_PROVIDER is a typo
    # to forgive, not an unknown provider.
    key = (name or os.environ.get("REC2SOP_PROVIDER")
           or "bailian").strip().lower()
    aliases = {"dashscope": "bailian", "aliyun": "bailian",
               "claude": "anthropic", "google": "gemini"}
    key = aliases.get(key, key)
    if key not in PROVIDERS:
        raise ValueError(
            f"unknown provider {key!r}: choose from "
            f"{', '.join(PROVIDER_NAMES)}")
    return PROVIDERS[key]


def load_auth_hook(spec: str):
    """Load ``module:function`` from REC2SOP_AUTH_HOOK.

    Fails fast with a clear message: a typo'd hook must not turn into
    a confusing 401 from the endpoint after frames are extracted.
    """
    module_name, sep, func_name = spec.partition(":")
    if not sep or not module_name or not func_name:
        raise ValueError(
            f"REC2SOP_AUTH_HOOK must look like 'module:function', "
            f"got {spec!r}")
    import importlib
    try:
        module = importlib.import_module(module_name)
    except ImportError as e:
        raise ValueError(
            f"REC2SOP_AUTH_HOOK: cannot import module "
            f"{module_name!r} ({e}); is it on PYTHONPATH?") from e
    hook = getattr(module, func_name, None)
    if hook is None:
        raise ValueError(
            f"REC2SOP_AUTH_HOOK: module {module_name!r} has no "
            f"attribute {func_name!r}")
    if not callable(hook):
        raise ValueError(
            f"REC2SOP_AUTH_HOOK: {spec!r} is not callable")
    return hook


def _image_payload(path: Path) -> tuple[str, str]:
    """(mime, base64) for a frame, re-encoded when that shrinks it.

    ffmpeg writes q:v 3 JPEGs (near-lossless, large). Re-encoding at
    quality 85 keeps the same pixels/dimensions — small print stays
    readable — while typically cutting upload size by a third or
    more. If re-encoding does not help, the original bytes are sent.
    """
    raw = path.read_bytes()
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as img:
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=85,
                                    optimize=True)
        if len(buf.getvalue()) < len(raw):
            raw, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    return mime, base64.b64encode(raw).decode()


def _image_data_url(path: Path) -> str:
    mime, b64 = _image_payload(path)
    return f"data:{mime};base64,{b64}"


def endpoint_is_local(base_url: str | None) -> bool:
    """True only for loopback endpoints (frames stay on this machine).

    A LAN address is still another machine, so it is *not* local for
    privacy-notice purposes even though it may be trusted.
    """
    from urllib.parse import urlparse
    host = (urlparse(base_url or "").hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def privacy_notice(client, frame_count: int, *,
                   transcript: bool = False, ocr: bool = False,
                   pre_redacted: int = 0,
                   text_redacted: int = 0) -> str:
    """One-line pre-send disclosure, shown before the model call.

    Names only provider/model/host — never the key or full URL
    (custom URLs can carry query credentials). Boxes drawn after
    generation are export-time, so the notice says so explicitly:
    users must not believe drawing a box hid the frame from the
    model. Pre-send regions (CLI --pre-redact / web upload options)
    are counted in the notice instead.
    """
    masked = (f" ({pre_redacted} region(s) pre-masked on every "
              f"frame)" if pre_redacted else "")
    extras = "".join([
        " + subtitle text" if transcript else "",
        " + OCR text" if ocr else ""])
    if text_redacted:
        extras += (f" ({text_redacted} sensitive-looking text "
                   f"value(s) pre-masked)")
    provider = getattr(client, "provider", None)
    if provider is None:  # mock / test double: no network call
        return (f"privacy: mock mode — {frame_count} keyframes stay "
                f"on this machine, nothing is sent")
    from urllib.parse import urlparse
    host = urlparse(getattr(client, "base_url", "") or "").hostname \
        or "unknown host"
    model = getattr(client, "model", "unknown model")
    if endpoint_is_local(getattr(client, "base_url", "")):
        return (f"privacy: sending {frame_count} keyframes{masked}{extras} to "
                f"local endpoint {provider}/{model} ({host}); "
                f"the video itself is not uploaded")
    return (f"privacy: sending {frame_count} keyframes{masked}{extras} to "
            f"{provider}/{model} ({host}); the video itself is not "
            f"uploaded, and redaction boxes drawn after generation "
            f"are export-time only — "
            f"it does NOT hide frames from the model. For secrets, "
            f"use --mock or a local model (ollama)")


class VisionClient:
    """One client, provider-shaped wire format.

    Resolution order: explicit argument > provider preset >
    provider-specific key env. REC2SOP_* env (model/base_url/key)
    applies only when no provider was explicitly chosen — or for
    ``custom``, whose whole point is env configuration. An explicit
    ``--provider ollama`` after exporting Bailian REC2SOP_* vars
    (the README Quick start order) must stay local, not silently
    send frames to DashScope on the exported key.
    """

    def __init__(self, model: str | None = None, base_url: str | None = None,
                 api_key: str | None = None, provider: str | None = None,
                 max_retries: int = 2):
        self.preset = resolve_provider(provider)
        self.provider = self.preset.name
        # Explicit provider (CLI --provider) beats REC2SOP_* env;
        # custom is configured *through* that env, so it keeps it.
        use_env = provider is None or self.provider == "custom"
        env_model = os.environ.get("REC2SOP_MODEL") if use_env else None
        env_base = os.environ.get("REC2SOP_BASE_URL") if use_env else None
        env_key = os.environ.get("REC2SOP_API_KEY", "") if use_env else ""
        # Strip copy-paste whitespace from every config value, and
        # reject a whitespace-only model here: it used to pass this
        # probe, extract frames, and only fail at the (paid) model
        # call with the endpoint's raw "provide a model" error.
        self.model = (model or env_model
                      or self.preset.default_model).strip()
        self.base_url = (base_url or env_base
                         or self.preset.base_url).strip().rstrip("/")
        if self.provider == "custom" and not self.base_url:
            raise ValueError(
                "provider custom needs an endpoint: set "
                "REC2SOP_BASE_URL (and REC2SOP_MODEL / "
                "REC2SOP_API_KEY), or pass --base-url; refusing to "
                "guess one")
        if not self.model:
            raise ValueError(
                "model name is empty/whitespace; check --model / "
                "REC2SOP_MODEL")
        if any(c.isspace() or ord(c) < 0x20 for c in self.base_url):
            # Never echo the URL: it may carry credentials.
            raise ValueError(
                "base URL must not contain whitespace or control "
                "characters")
        self.api_key = (api_key or env_key).strip()
        if not self.api_key:
            for env in self.preset.key_envs:
                if os.environ.get(env, "").strip():
                    self.api_key = os.environ[env].strip()
                    break
        # Optional local auth hook (REC2SOP_AUTH_HOOK=module:function)
        # for setups without a static key; loaded eagerly so a bad
        # spec fails before any frames are extracted.
        hook_spec = os.environ.get("REC2SOP_AUTH_HOOK", "").strip()
        self.auth_hook = load_auth_hook(hook_spec) if hook_spec else None
        # Never send a key (or the frames) over plaintext HTTP to a
        # non-loopback endpoint: a typo'd/custom base URL must fail
        # loudly instead of leaking credentials on the wire. Local
        # endpoints (Ollama, LAN test servers without a key) stay OK.
        # An auth hook injects credentials too, so it gets the same
        # refusal.
        from urllib.parse import urlparse
        parsed = urlparse(self.base_url)
        if parsed.scheme not in ("http", "https"):
            # Never echo the URL: it may carry credentials.
            raise ValueError(
                "base URL must be http(s), got scheme "
                f"{parsed.scheme!r}")
        if parsed.fragment:
            raise ValueError(
                "base URL must not contain a fragment")
        # Userinfo/query credentials are allowed (some gateways use
        # them) but must never be echoed: collect them for _scrub.
        from urllib.parse import parse_qsl, unquote
        self._url_secrets = [unquote(v) for v in
                             (parsed.username, parsed.password) if v]
        self._url_secrets += [v for _k, v in
                              parse_qsl(parsed.query) if len(v) >= 4]
        try:
            _ = parsed.port  # raises on out-of-range / non-numeric
        except ValueError:
            raise ValueError(
                "base URL has an invalid port") from None
        if not parsed.hostname:
            raise ValueError("base URL has no host")
        if parsed.scheme == "http" and (self.api_key or self.auth_hook) and \
                (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(
                "refusing to send credentials over plain http to "
                f"{parsed.hostname!r}; use https or a loopback endpoint")
        self.usage: dict = {}
        self.max_retries = max(0, max_retries)

    def has_credentials(self) -> bool:
        return bool(self.api_key) or self.auth_hook is not None \
            or not self.preset.needs_key

    # -- request shaping ------------------------------------------------
    def build_request(self, image_paths: list[Path], prompt: str,
                      max_tokens: int = 3000,
                      ) -> tuple[str, bytes, dict[str, str]]:
        """(url, body, headers) for the provider's protocol."""
        if self.preset.protocol == "anthropic":
            content: list[dict] = []
            for p in image_paths:
                mime, b64 = _image_payload(p)
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": mime, "data": b64}})
            content.append({"type": "text", "text": prompt})
            body = json.dumps({
                "model": self.model, "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": content}],
            }).encode()
            return (f"{self.base_url}/messages", body, {
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01"})
        content = [{"type": "image_url",
                    "image_url": {"url": _image_data_url(p)}}
                   for p in image_paths]
        content.append({"type": "text", "text": prompt})
        body = json.dumps({"model": self.model, "max_tokens": max_tokens,
                           "messages": [{"role": "user",
                                         "content": content}]}).encode()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return f"{self.base_url}/chat/completions", body, headers

    def parse_response(self, data: dict) -> str:
        if not isinstance(data, dict):
            raise RuntimeError(
                f"Unexpected endpoint response: "
                f"{self._scrub(str(data))[:500]}")
        usage = data.get("usage")
        self.usage = usage if isinstance(usage, dict) else {}
        # Truncation must not masquerade as "unparseable JSON": with
        # many frames the step list can exceed max_tokens, and the
        # fix (fewer frames / bigger budget) is different.
        if data.get("stop_reason") == "max_tokens":
            raise RuntimeError(
                "vision model output truncated (max_tokens); "
                "retry with fewer --max-frames")
        try:
            if self.preset.protocol == "anthropic":
                blocks = data["content"]
                text = "".join(b.get("text", "") for b in blocks
                               if isinstance(b, dict)
                               and b.get("type") == "text")
                if not text:
                    raise KeyError("no text block")
                return text
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise RuntimeError(
                    "vision model output truncated (finish_reason="
                    "length); retry with fewer --max-frames")
            content = choice["message"]["content"]
            if isinstance(content, list):
                # Some OpenAI-compatible gateways return content
                # parts instead of a plain string.
                content = "".join(
                    part.get("text", "") for part in content
                    if isinstance(part, dict)
                    and part.get("type") in ("text", "output_text"))
            if not isinstance(content, str) or not content.strip():
                raise KeyError("empty message content")
            return content
        except RuntimeError:
            raise
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise RuntimeError(
                f"Unexpected endpoint response: "
                f"{self._scrub(str(data))[:500]}") from e

    def chat_with_images(self, image_paths: list[Path], prompt: str,
                         max_tokens: int = 3000) -> str:
        if not self.has_credentials():
            envs = " / ".join(("REC2SOP_API_KEY",) + self.preset.key_envs)
            raise RuntimeError(
                f"No API key for provider {self.provider}. Set {envs} "
                f"(BYOK) or REC2SOP_AUTH_HOOK=module:function, or run "
                f"with --mock for a zero-key demo.")
        url, body, headers = self.build_request(image_paths, prompt,
                                                max_tokens)
        return self.parse_response(self._post_with_retries(url, body, headers))

    def _scrub(self, text: str) -> str:
        """Remove our own key from endpoint-echoed text before it
        reaches stderr/logs (a hostile/broken endpoint can reflect
        the Authorization header in its error body)."""
        if self.api_key and len(self.api_key) >= 8:
            text = text.replace(self.api_key, "[redacted]")
        for secret in getattr(self, "_url_secrets", []):
            if len(secret) >= 4:
                text = text.replace(secret, "[redacted]")
        return text

    # -- transport --------------------------------------------------------
    @staticmethod
    def _opener() -> urllib.request.OpenerDirector:
        """Opener that strips credentials on cross-origin redirects.

        urllib forwards headers across redirects by default, so a
        compromised/misconfigured endpoint could 302 the key (or a
        cookie / auth-hook header) to a third party. Any change of
        host, port, or an https->http downgrade counts as a new
        origin: strip every credential-class header (name matches
        auth/token/secret/key/cookie/credential), not just
        Authorization/x-api-key. Same-origin redirects keep headers.
        """
        def _origin(u):
            port = u.port or (443 if u.scheme == "https" else 80)
            return (u.scheme, (u.hostname or "").lower(), port)

        def _credential_header(name: str) -> bool:
            n = name.lower()
            return any(word in n for word in (
                "auth", "token", "secret", "cookie", "credential",
                "api-key", "apikey"))

        class _StripAuth(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                new = super().redirect_request(
                    req, fp, code, msg, headers, newurl)
                if new is not None:
                    from urllib.parse import urlparse
                    old_u, new_u = urlparse(req.full_url), \
                        urlparse(new.full_url)
                    downgrade = old_u.scheme == "https" \
                        and new_u.scheme != "https"
                    if _origin(old_u) != _origin(new_u) or downgrade:
                        for h in list(new.headers):
                            if _credential_header(h):
                                del new.headers[h]
                return new
        return urllib.request.build_opener(_StripAuth)

    def _post_once(self, url: str, body: bytes,
                   headers: dict[str, str]) -> dict:
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
        read_response = None
        if self.auth_hook is not None:
            # The hook may mutate the request (inject credentials)
            # and may return its own response reader; None means
            # default JSON parsing below.
            read_response = self.auth_hook(req)
        with self._opener().open(
                req, timeout=VISION_TIMEOUT_SECONDS) as resp:
            if read_response is not None:
                return read_response(resp)
            # Bound the body: a broken/hostile endpoint streaming
            # gigabytes must not OOM the client. Step JSON is KBs.
            raw = resp.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024:
                raise RuntimeError(
                    "vision endpoint response too large (>10 MB)")
            try:
                return json.loads(raw.decode())
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise RuntimeError(
                    "vision endpoint returned non-JSON response: "
                    f"{self._scrub(repr(raw[:200]))}") from e

    def _post_with_retries(self, url: str, body: bytes,
                           headers: dict[str, str]) -> dict:
        """POST, retrying transient failures with exponential backoff.

        A 429/503 mid-generation used to lose the whole run (frames
        extracted, minutes waited). Retry-After is honoured when the
        endpoint sends it; total added wait is capped.
        """
        attempt = 0
        while True:
            try:
                return self._post_once(url, body, headers)
            except urllib.error.HTTPError as e:
                # Bounded read: an error body can be arbitrarily
                # large; only a snippet is ever shown.
                detail = self._scrub(
                    e.read(65536).decode(errors="replace"))[:500]
                if e.code not in RETRYABLE_STATUS or attempt >= self.max_retries:
                    raise RuntimeError(
                        f"Vision endpoint returned HTTP {e.code}: {detail}"
                    ) from e
                wait = min(30.0, 2.0 ** attempt * 2)
                retry_after = (e.headers.get("Retry-After")
                               if e.headers else None)
                if retry_after and retry_after.isdigit():
                    wait = min(60.0, float(retry_after))
                elif retry_after:
                    # HTTP-date form (RFC 9110 allows both).
                    try:
                        from email.utils import parsedate_to_datetime
                        import datetime
                        when = parsedate_to_datetime(retry_after)
                        delta = (when - datetime.datetime.now(
                            datetime.timezone.utc)).total_seconds()
                        if delta > 0:
                            wait = min(60.0, delta)
                    except (TypeError, ValueError):
                        pass
            except (urllib.error.URLError, ConnectionError,
                    TimeoutError) as e:
                # ConnectionResetError & friends are the most
                # transient failure of all, yet used to escape as a
                # bare "[Errno 104]" with no retry. Same treatment
                # as URLError; final message names provider/host in
                # plain words, never a raw errno.
                if attempt >= self.max_retries:
                    from urllib.parse import urlparse
                    host = urlparse(url).hostname or "the endpoint"
                    if isinstance(e, TimeoutError):
                        what = "timed out"
                    elif isinstance(e, ConnectionError):
                        what = "connection was reset"
                    else:
                        what = self._scrub(str(e.reason))
                    raise RuntimeError(
                        f"Cannot reach vision endpoint for provider "
                        f"{self.provider} at {host} ({what}) after "
                        f"{attempt + 1} attempts; check your network "
                        f"and the provider status, then retry") from e
                wait = min(30.0, 2.0 ** attempt * 2)
            attempt += 1
            time.sleep(wait)


class MockVisionClient:
    """Zero-key demo client: one placeholder step per keyframe.

    Lets anyone try the full pipeline (extraction, dedup, rendering)
    before bringing their own key. Output is clearly marked as mock.
    """

    is_mock = True

    def __init__(self, lang: str = "zh"):
        self.lang = normalize_lang(lang)
        self.usage: dict = {"mock": True}

    def chat_with_images(self, image_paths: list[Path], prompt: str,
                         max_tokens: int = 3000) -> str:
        s = strings(self.lang)
        steps = [{
            "title": s["mock_title"].format(i=i),
            "detail": s["mock_detail"],
            "frame_index": i, "click": None}
            for i in range(1, len(image_paths) + 1)]
        return json.dumps(steps, ensure_ascii=False)
