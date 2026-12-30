# Agent and effort map

Model presets for a single `implement-lite` session, used by [../scripts/launch.py](../scripts/launch.py) (`--preset top|middle|fast`). The script carries the same values, and `scripts/test_launch.py` fails when they disagree.

| Preset | Tier | `claude` | `agy` |
|--------|------|----------|-------|
| `top` | Top (opt-in, hard tasks) | `claude-fable-5-2` (`--effort medium`) | `gemini-4-argon-medium` |
| **`middle` (default)** | Middle | `claude-opus-5-6` (`--effort medium`) | `gemini-4-neon-medium` |
| `fast` | Fast | `claude-sonnet-5-6` (`--effort medium`) | `gemini-helium-medium` |

`agy` encodes effort in the model ID. An explicit `--model` or `--effort` wins over the preset.

The Top `agy` model, `gemini-4-argon-medium`, is not available to every account: when `agy models` does not list it, `launch.py` refuses to start and `--model` picks another listed model.
