# Silero TTS normalizer overlay

Russian text normalization patches for the
`navatusein/silero-tts-service` image. These files are mounted over the image's
own `app/normalizer.py` and `app/handlers.py`; the upstream image supplies the
rest of the service and the Silero models.

The overlay improves:

- dates and times spoken in Russian;
- units (duration, temperature, distance, etc.);
- number agreement/gender/case for Russian nouns;
- Markdown cleanup before synthesis;
- a small pause before speech when `HA_FIX=true` in the image.

## Usage

Copy `compose.example.yaml` to your own deployment stack, adjust the model and
audio paths for your host, and start the service. Do not commit the real model
or audio volumes.

```sh
docker compose -f services/tts-normalizer/compose.example.yaml up -d
```

The files contain no personal data or deployment-specific values.
