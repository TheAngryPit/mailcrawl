"""Local MLX-VLM embedding adapter for validated EG2 media parts."""

import json
from pathlib import Path


class Encoder:
    def __init__(self, checkpoint: Path):
        import mlx.core as mx
        from mlx_vlm.embedding_loader import load_embedding_model
        from mlx_vlm.models.embedding_gemma2.image_processing_embedding_gemma2 import (
            EmbeddingGemma2ImageProcessor,
        )
        from transformers import AutoTokenizer
        from transformers.models.gemma4.feature_extraction_gemma4 import (
            Gemma4AudioFeatureExtractor,
        )

        mx.set_memory_limit(2 * 1024**3)
        mx.set_cache_limit(32 * 1024**2)
        checkpoint = Path(checkpoint)
        config_path = checkpoint / "processor_config.json"
        config = json.loads(config_path.read_text()) if config_path.exists() else {}
        audio_config = dict(config.get("feature_extractor", {}))
        rate = audio_config.get("sampling_rate", 16000)
        if rate != 16000:
            raise ValueError("Expected 16 kHz audio extractor")
        for key in ("frame_length", "hop_length"):
            if key in audio_config:
                audio_config[key + "_ms"] = audio_config[key] * 1000 / rate
        image_config = dict(config.get("image_processor", {}))
        image_config.update(do_resize=False, max_soft_tokens=70)
        self.mx = mx
        self.audio_processor = Gemma4AudioFeatureExtractor(**audio_config)
        self.image_processor = EmbeddingGemma2ImageProcessor(**image_config)
        self.tokenizer = AutoTokenizer.from_pretrained(checkpoint, local_files_only=True)
        self.model = load_embedding_model(checkpoint)

    def encode(self, parts: list[tuple[int, bytes]]) -> list[float]:
        import numpy as np

        mx = self.mx
        cfg = self.model.config
        tokenizer = self.tokenizer
        ids = [tokenizer.bos_token_id]
        images = []
        frames = []
        args = {}
        for kind, raw in parts:
            if kind == 0:
                text_ids = tokenizer.encode(raw.decode("utf-8"), add_special_tokens=False)
                if set(text_ids).intersection(tokenizer.all_special_ids):
                    raise ValueError("Special tokens are not allowed in text")
                ids.extend(text_ids)
            elif kind in (1, 3):
                pixels = np.frombuffer(raw, dtype=np.uint8)
                if pixels.size != 384 * 384 * 3:
                    raise ValueError("Expected 384x384 RGB bytes")
                pixels = pixels.reshape(384, 384, 3)
                (images if kind == 1 else frames).append(pixels)
                token = cfg.image_token_id if kind == 1 else cfg.video_token_id
                ids.extend([cfg.boi_token_id] + [token] * 64 + [cfg.eoi_token_id])
            elif kind == 2:
                if "input_features" in args:
                    raise ValueError("Multiple audio segments are unsupported")
                if not raw or len(raw) % 2:
                    raise ValueError("Expected nonempty PCM16LE audio")
                waveform = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                features = self.audio_processor(
                    [waveform], padding=False, pad_to_multiple_of=None,
                    sampling_rate=16000, return_tensors="np",
                )
                count = int(features["input_features_mask"][0][::2][::2].sum())
                ids.extend([cfg.boa_token_id] + [cfg.audio_token_id] * count + [cfg.eoa_token_index])
                args["input_features"] = mx.array(features["input_features"])
                args["input_features_mask"] = mx.array(features["input_features_mask"])
            else:
                raise ValueError(f"Unsupported part kind: {kind}")
            if len(ids) + 1 > 8192:
                raise ValueError("Sequence exceeds 8192 tokens")

        ids.append(tokenizer.eos_token_id)
        for values, pixel_key, position_key in (
            (images, "pixel_values", "image_position_ids"),
            (frames, "pixel_values_videos", "video_position_ids"),
        ):
            if values:
                processed = self.image_processor(values, return_tensors="np")
                if list(processed["num_soft_tokens_per_image"]) != [64] * len(values):
                    raise ValueError("Expected 64 tokens per image or video frame")
                args[pixel_key] = mx.array(processed["pixel_values"])
                args[position_key] = mx.array(processed["image_position_ids"])
        args["input_ids"] = mx.array([ids])
        vector = self.model(**args).text_embeds
        mx.eval(vector)
        values = np.asarray(vector.tolist()[0], dtype=np.float64)
        if values.shape != (768,) or not np.isfinite(values).all():
            raise ValueError("Expected a finite 768-dimensional embedding")
        norm = float(np.linalg.norm(values))
        if not np.isfinite(norm) or norm == 0:
            raise ValueError("Expected a nonzero embedding")
        return (values / norm).tolist()
