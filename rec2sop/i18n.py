"""Output-language strings for generated SOPs (zh/en/ja/ko/es).

Only the *generated document* is localized; CLI help and the web UI
chrome stay zh/en. Adding a language = one entry here + one prompt in
pipeline.PROMPTS. Unknown codes fall back to zh so a typo in the web
API never crashes an export.
"""
from __future__ import annotations

LANGS = ("zh", "en", "ja", "ko", "es")

HTML_LANG = {"zh": "zh-CN", "en": "en", "ja": "ja", "ko": "ko", "es": "es"}

STRINGS: dict[str, dict[str, str]] = {
    "zh": {
        "doc_title": "操作 SOP",
        "doc_title_generated": "操作 SOP（由录屏自动生成）",
        "step": "步骤",
        "sep": "：", "ts": "（{ts:.0f}s）",
        "source": "来源视频：`{name}`，关键帧 {frames} 张，步骤 {steps} 步。",
        "mock_title": "画面 {i}（mock）",
        "mock_detail": "Mock 模式：未调用视觉模型。设置 REC2SOP_API_KEY "
                       "后可生成真实步骤。",
        "transcript": "旁白字幕",
        "overview": "概览",
        "prerequisites": "准备",
        "prerequisites_body": "（在此补充开始前需要的账号、权限或材料。）",
        "checklist": "操作清单",
    },
    "en": {
        "doc_title": "Operation SOP",
        "doc_title_generated": "Operation SOP (auto-generated from recording)",
        "step": "Step",
        "sep": ": ", "ts": " ({ts:.0f}s)",
        "source": "Source: `{name}`, {frames} keyframes, {steps} steps.",
        "mock_title": "Screen {i} (mock)",
        "mock_detail": "Mock mode: no vision model was called. "
                       "Set REC2SOP_API_KEY to generate real steps.",
        "transcript": "Narration transcript",
        "overview": "Overview",
        "prerequisites": "Before you start",
        "prerequisites_body": "(Add accounts, permissions or materials "
                              "needed before starting.)",
        "checklist": "Checklist",
    },
    "ja": {
        "doc_title": "操作 SOP",
        "doc_title_generated": "操作 SOP（録画から自動生成）",
        "step": "ステップ",
        "sep": "：", "ts": "（{ts:.0f}s）",
        "source": "出典動画：`{name}`、キーフレーム {frames} 枚、"
                  "ステップ {steps} 件。",
        "mock_title": "画面 {i}（mock）",
        "mock_detail": "Mock モード：ビジョンモデルは呼び出されて"
                       "いません。REC2SOP_API_KEY を設定すると実際の"
                       "ステップを生成できます。",
        "transcript": "ナレーション字幕",
        "overview": "概要",
        "prerequisites": "事前準備",
        "prerequisites_body": "（開始前に必要なアカウント・権限・資料を"
                              "ここに記入してください。）",
        "checklist": "チェックリスト",
    },
    "ko": {
        "doc_title": "작업 SOP",
        "doc_title_generated": "작업 SOP(녹화에서 자동 생성)",
        "step": "단계",
        "sep": ": ", "ts": " ({ts:.0f}s)",
        "source": "원본 동영상: `{name}`, 키프레임 {frames}장, "
                  "단계 {steps}개.",
        "mock_title": "화면 {i}(mock)",
        "mock_detail": "Mock 모드: 비전 모델을 호출하지 않았습니다. "
                       "REC2SOP_API_KEY를 설정하면 실제 단계를 "
                       "생성할 수 있습니다.",
        "transcript": "내레이션 자막",
        "overview": "개요",
        "prerequisites": "시작하기 전에",
        "prerequisites_body": "(시작 전에 필요한 계정, 권한 또는 자료를 "
                              "여기에 적어 주세요.)",
        "checklist": "체크리스트",
    },
    "es": {
        "doc_title": "SOP de operación",
        "doc_title_generated": "SOP de operación (generado automáticamente "
                               "desde la grabación)",
        "step": "Paso",
        "sep": ": ", "ts": " ({ts:.0f}s)",
        "source": "Fuente: `{name}`, {frames} fotogramas clave, "
                  "{steps} pasos.",
        "mock_title": "Pantalla {i} (mock)",
        "mock_detail": "Modo mock: no se llamó a ningún modelo de visión. "
                       "Configura REC2SOP_API_KEY para generar pasos reales.",
        "transcript": "Transcripción de la narración",
        "overview": "Resumen",
        "prerequisites": "Antes de empezar",
        "prerequisites_body": "(Añade las cuentas, permisos o materiales "
                              "necesarios antes de empezar.)",
        "checklist": "Lista de verificación",
    },
}


def normalize_lang(lang: str | None) -> str:
    if not isinstance(lang, str):
        return "zh"  # malformed API payloads must not crash exports
    lang = lang.strip().lower().replace("_", "-").split("-")[0]
    return lang if lang in STRINGS else "zh"


def strings(lang: str | None) -> dict[str, str]:
    return STRINGS[normalize_lang(lang)]


def step_heading(i: int, title: str, lang: str,
                 timestamp: float | None = None) -> str:
    s = strings(lang)
    suffix = (s["ts"].format(ts=timestamp)
              if timestamp is not None else "")
    return f"{s['step']} {i}{s['sep']}{title}{suffix}"
