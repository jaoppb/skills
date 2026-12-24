# Agent and effort map

Model presets for a single `implement-lite` session, used by [../scripts/launch.py](../scripts/launch.py) (`--preset top|middle|fast`). The script carries the same values, and `scripts/test_launch.py` fails when they disagree.

| Preset | Tier | `claude` | `agy` |
|--------|------|----------|-------|
| `top` | Top (opt-in, hard tasks) | `claude-fable-5-2` (`--effort medium`) | `gemini-4-neon-medium` |
| **`middle` (default)** | Middle | `claude-opus-5-6` (`--effort medium`) | `gemini-4-argon-medium` |
| `fast` | Fast | `claude-sonnet-5-6` (`--effort medium`) | `gemini-4-hydrogen-medium` |

`agy` encodes effort in the model ID. An explicit `--model` or `--effort` wins over the preset.
