class MlxBackend:
    def transcribe(self, path, model, lang):
        import mlx_whisper  # lazy
        res = mlx_whisper.transcribe(
            str(path), path_or_hf_repo=model, language=lang,
            condition_on_previous_text=False, verbose=False)
        return {
            "language": res.get("language", lang or "unknown"),
            "segments": [{"start": s["start"], "end": s["end"], "text": s["text"]}
                         for s in res.get("segments", [])],
        }

    def model_ready(self, model) -> bool:
        try:
            from huggingface_hub import try_to_load_from_cache
            return isinstance(try_to_load_from_cache(model, "config.json"), str)
        except Exception:
            return False

    def download(self, model) -> None:
        from huggingface_hub import snapshot_download
        snapshot_download(model)
