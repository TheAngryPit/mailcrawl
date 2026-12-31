"""Exercise the MLX-VLM EG2 text forward pass with synthetic weights."""
import ctypes
import json
import platform
import sys

metal = ctypes.CDLL('/System/Library/Frameworks/Metal.framework/Metal')
metal.MTLCreateSystemDefaultDevice.restype = ctypes.c_void_p
if not metal.MTLCreateSystemDefaultDevice():
    sys.exit('Metal unavailable: MTLCreateSystemDefaultDevice returned nil')

import mlx.core as mx
from mlx_vlm.models.embedding_gemma2.config import ModelConfig, TextConfig
from mlx_vlm.models.embedding_gemma2.embedding_gemma2 import Model

if not mx.metal.is_available():
    sys.exit('MLX Metal backend unavailable')
mx.set_memory_limit(512 << 20)
mx.set_cache_limit(16 << 20)
mx.set_default_device(mx.gpu)
mx.random.seed(78)
model = Model(ModelConfig(text_config=TextConfig(
    vocab_size=256, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
    num_attention_heads=2, num_key_value_heads=1, head_dim=32,
    hidden_size_per_layer_input=0, per_layer_config={'01': {'head_dim':32, 'num_key_value_heads':1}})))
model.eval()
tokens = mx.array([[1, 20, 30, 2], [1, 42, 56, 2]])
gpu = model(tokens).text_embeds
mx.eval(gpu)
mx.synchronize()
peak = mx.get_peak_memory()
mx.set_default_device(mx.cpu)
cpu = model(tokens).text_embeds
error = mx.max(mx.abs(gpu - cpu)).item()
if gpu.shape != (2, 768) or not 0 <= error < 1e-4 or not peak or mx.all(gpu[0] == gpu[1]).item():
    sys.exit('Metal embedding mismatch')
print(json.dumps(dict(macOS=platform.mac_ver()[0], backend='Metal', shape=gpu.shape,
                      peak_bytes=peak, max_error=error, synthetic_weights=True)))
