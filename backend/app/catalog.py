"""Curated catalog of installable local models.

Ollama has no metadata API, so we keep a hand-maintained list with the info the
"Add AI" page shows: size, RAM needed, family, capability, blurb. Users can also
pull anything by name (see /api/models/pull) — this list is just the guided menu.

Sizes are approximate download sizes (GB) for the default quantization.
"""

CATALOG = [
    {"name": "gemma2:2b", "label": "Gemma 2 · 2B", "params": "2B", "size_gb": 1.6,
     "min_ram_gb": 8, "family": "Gemma", "tags": ["chat"],
     "description": "Tiny, fast Google model. Great for quick replies and weak hardware."},
    {"name": "llama3.2:3b", "label": "Llama 3.2 · 3B", "params": "3B", "size_gb": 2.0,
     "min_ram_gb": 8, "family": "Llama", "tags": ["chat"],
     "description": "Meta's small all-rounder. A solid default for general chat."},
    {"name": "qwen2.5:3b", "label": "Qwen 2.5 · 3B", "params": "3B", "size_gb": 1.9,
     "min_ram_gb": 8, "family": "Qwen", "tags": ["chat"],
     "description": "Strong small multilingual model. Good council panel member."},
    {"name": "phi3.5", "label": "Phi 3.5 · 3.8B", "params": "3.8B", "size_gb": 2.2,
     "min_ram_gb": 8, "family": "Phi", "tags": ["chat"],
     "description": "Microsoft's reasoning-focused small model."},
    {"name": "mistral", "label": "Mistral · 7B", "params": "7B", "size_gb": 4.1,
     "min_ram_gb": 16, "family": "Mistral", "tags": ["chat"],
     "description": "Popular, well-rounded 7B. A good judge for the council."},
    {"name": "llama3.1:8b", "label": "Llama 3.1 · 8B", "params": "8B", "size_gb": 4.9,
     "min_ram_gb": 16, "family": "Llama", "tags": ["chat"],
     "description": "Capable 8B — the sweet spot for an 8GB-VRAM GPU like the RTX 4060."},
    {"name": "qwen2.5:7b", "label": "Qwen 2.5 · 7B", "params": "7B", "size_gb": 4.7,
     "min_ram_gb": 16, "family": "Qwen", "tags": ["chat"],
     "description": "Excellent general 7B with strong instruction following."},
    {"name": "qwen2.5-coder:7b", "label": "Qwen 2.5 Coder · 7B", "params": "7B", "size_gb": 4.7,
     "min_ram_gb": 16, "family": "Qwen", "tags": ["code"],
     "description": "Code-specialized 7B. Useful for the future build workspace."},
    {"name": "llava:7b", "label": "LLaVA · 7B", "params": "7B", "size_gb": 4.7,
     "min_ram_gb": 16, "family": "LLaVA", "tags": ["vision"],
     "description": "Multimodal — can look at images as well as chat."},
    {"name": "gemma2:9b", "label": "Gemma 2 · 9B", "params": "9B", "size_gb": 5.4,
     "min_ram_gb": 16, "family": "Gemma", "tags": ["chat"],
     "description": "Larger Gemma with noticeably better answers than the 2B."},
    {"name": "qwen2.5:14b", "label": "Qwen 2.5 · 14B", "params": "14B", "size_gb": 9.0,
     "min_ram_gb": 32, "family": "Qwen", "tags": ["chat"],
     "description": "Strong mid-size model. Best on the 32GB PC."},
    {"name": "deepseek-coder-v2:16b", "label": "DeepSeek Coder V2 · 16B", "params": "16B", "size_gb": 8.9,
     "min_ram_gb": 32, "family": "DeepSeek", "tags": ["code"],
     "description": "Heavyweight coding model for the 32GB PC."},

    # --- newer / additional models ---------------------------------------
    {"name": "qwen2.5:0.5b", "label": "Qwen 2.5 · 0.5B", "params": "0.5B", "size_gb": 0.4,
     "min_ram_gb": 8, "family": "Qwen", "tags": ["chat"],
     "description": "Ultra-tiny — instant replies, runs on almost anything."},
    {"name": "llama3.2:1b", "label": "Llama 3.2 · 1B", "params": "1B", "size_gb": 1.3,
     "min_ram_gb": 8, "family": "Llama", "tags": ["chat"],
     "description": "Very small Meta model for fast, lightweight chat."},
    {"name": "gemma3:4b", "label": "Gemma 3 · 4B", "params": "4B", "size_gb": 3.3,
     "min_ram_gb": 8, "family": "Gemma", "tags": ["chat", "vision"],
     "description": "Newer Gemma 3 — small, multimodal, strong for its size."},
    {"name": "gemma3:12b", "label": "Gemma 3 · 12B", "params": "12B", "size_gb": 8.1,
     "min_ram_gb": 16, "family": "Gemma", "tags": ["chat", "vision"],
     "description": "Mid-size Gemma 3 with vision. Great on the 32GB PC."},
    {"name": "qwen3:8b", "label": "Qwen 3 · 8B", "params": "8B", "size_gb": 5.2,
     "min_ram_gb": 16, "family": "Qwen", "tags": ["chat"],
     "description": "Latest Qwen 3 generation — strong general reasoning."},
    {"name": "deepseek-r1:7b", "label": "DeepSeek R1 · 7B", "params": "7B", "size_gb": 4.7,
     "min_ram_gb": 16, "family": "DeepSeek", "tags": ["chat", "reasoning"],
     "description": "Reasoning model that shows its thinking. Good council member."},
    {"name": "deepseek-r1:14b", "label": "DeepSeek R1 · 14B", "params": "14B", "size_gb": 9.0,
     "min_ram_gb": 32, "family": "DeepSeek", "tags": ["chat", "reasoning"],
     "description": "Larger reasoning model — best on the 32GB PC."},
    {"name": "phi4", "label": "Phi 4 · 14B", "params": "14B", "size_gb": 9.1,
     "min_ram_gb": 16, "family": "Phi", "tags": ["chat"],
     "description": "Microsoft's Phi-4 — punches above its weight on reasoning."},
    {"name": "mistral-nemo", "label": "Mistral Nemo · 12B", "params": "12B", "size_gb": 7.1,
     "min_ram_gb": 16, "family": "Mistral", "tags": ["chat"],
     "description": "12B Mistral/NVIDIA collab with a long context window."},
    {"name": "llama3.2-vision:11b", "label": "Llama 3.2 Vision · 11B", "params": "11B", "size_gb": 7.8,
     "min_ram_gb": 16, "family": "Llama", "tags": ["vision"],
     "description": "Meta's multimodal model — reads images and chats."},
    {"name": "glm4:9b", "label": "GLM-4 · 9B", "params": "9B", "size_gb": 5.5,
     "min_ram_gb": 16, "family": "GLM", "tags": ["chat"],
     "description": "Zhipu's GLM-4 (the 'GLM' family). Strong bilingual chat."},

    # --- 2026 prominent models (verify newest via "Load popular" in the app) ---
    {"name": "qwen3:14b", "label": "Qwen 3 · 14B", "params": "14B", "size_gb": 9.3,
     "min_ram_gb": 16, "family": "Qwen", "tags": ["chat", "reasoning"],
     "description": "Qwen 3 mid-size — the fastest-growing family in the library."},
    {"name": "qwen3:30b", "label": "Qwen 3 · 30B (MoE)", "params": "30B", "size_gb": 18.0,
     "min_ram_gb": 32, "family": "Qwen", "tags": ["chat", "reasoning"],
     "description": "Strong all-round MoE model. Best on the 32GB PC."},
    {"name": "deepseek-r1:8b", "label": "DeepSeek R1 · 8B", "params": "8B", "size_gb": 5.2,
     "min_ram_gb": 16, "family": "DeepSeek", "tags": ["chat", "reasoning"],
     "description": "Newer R1 distill — solid reasoning at 8B."},
    {"name": "gpt-oss:20b", "label": "gpt-oss · 20B", "params": "20B", "size_gb": 14.0,
     "min_ram_gb": 16, "family": "gpt-oss", "tags": ["chat", "reasoning"],
     "description": "OpenAI's open-weight model. Capable general/reasoning chat."},
]


def fit(min_ram_gb: int | None, host_ram_gb: float) -> str:
    """How comfortably a model fits this machine: ok | tight | over | unknown."""
    if not min_ram_gb:
        return "unknown"
    if min_ram_gb <= host_ram_gb - 4:
        return "ok"
    if min_ram_gb <= host_ram_gb:
        return "tight"
    return "over"
