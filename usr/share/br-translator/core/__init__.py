# -*- coding: utf-8 -*-
"""
Núcleo do BR-translator (sem dependência de GTK).

    translator.py     idiomas, provedores, configuração, histórico, prompt,
                      clientes das APIs (OpenRouter e Maritaca AI) e modo terminal
    models.py         catálogo de modelos: recomendados (models.json/GitHub),
                      listas dos provedores e substituições
    secret_store.py   chaves de API em secrets.json (permissão 0600)
    updater.py        verificação, download e instalação de atualizações
    tts.py            leitura em voz alta local com o Piper (vozes, tocador,
                      download de vozes)
    local_llm.py      IA local: hardware, plano de GPU/RAM (MoE), llama-server
                      gerenciado, download de modelos GGUF e diagnóstico

Os submódulos models, secret_store, updater, tts e local_llm são importados sob demanda:

    from core import updater

Uso nos outros módulos:

    import core
    core.translate(...)

Licença: GPL-3.0-or-later
"""

from .translator import (  # noqa: F401
    APP_ID,
    APP_NAME,
    AUTO,
    CONFIG_DIR,
    DATA_DIR,
    DEFAULTS,
    HEADER_INSTRUCTION,
    LANGUAGES,
    PROVIDER_IDS,
    PROVIDERS,
    REMOTE_PROVIDER_IDS,
    REPO_URL,
    SECRET_KEYS,
    SYSTEM_PROMPT,
    TONE_IDS,
    TONES,
    VERSION,
    ApiError,
    Cancelled,
    Config,
    History,
    LocalServerDown,
    Provider,
    StreamParser,
    TranslationRequest,
    TranslationResult,
    build_messages,
    chat_completion,
    clean_output,
    cli_main,
    effective_temperature,
    is_portuguese,
    lang_name,
    lang_prompt_name,
    list_models,
    normalize_lang,
    request_from_config,
    request_key,
    translate,
)

__all__ = [
    "APP_ID", "APP_NAME", "AUTO", "CONFIG_DIR", "DATA_DIR", "DEFAULTS",
    "HEADER_INSTRUCTION", "LANGUAGES", "PROVIDER_IDS", "PROVIDERS", "REMOTE_PROVIDER_IDS",
    "REPO_URL",
    "SECRET_KEYS", "SYSTEM_PROMPT", "TONE_IDS", "TONES", "VERSION", "ApiError", "Cancelled",
    "Config", "History", "LocalServerDown", "Provider", "StreamParser", "TranslationRequest",
    "TranslationResult", "build_messages", "chat_completion", "clean_output",
    "cli_main", "effective_temperature", "is_portuguese", "lang_name", "lang_prompt_name", "list_models",
    "normalize_lang", "request_from_config", "request_key", "translate",
]
