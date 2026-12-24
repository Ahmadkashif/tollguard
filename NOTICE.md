# Third-party material

The code and docs in this repo are MIT-licensed (see `LICENSE`).

No third-party data is committed yet. Datasets are downloaded at build time and are never committed. Any dataset-derived file added later is listed here with its source and licence.

## Container images

No image is committed. The compose files name each one by its full digest.

| Image | Licence |
|---|---|
| python 3.12-slim | PSF-2.0, on Debian packages with their own licences |
| Redis 8 | your choice of RSALv2, SSPLv1 or AGPL-3.0 |
| Prometheus | Apache-2.0 |
| Grafana | AGPL-3.0 |
| Jaeger | Apache-2.0 |

## Audio in the deck

`voice_error.mp3` and `voice_hang.mp3` are recordings from the pretend phone company on this machine, with the real speech models. Every voice in them is synthetic: Kokoro-82M (Apache-2.0) for the agent and the caller, and espeak-ng (GPL-3.0, the program only) for the backup voice. No person and no dataset is in them.

## Telemetry

onnxruntime 1.31.1 contains a client that reports usage to Microsoft. This project turns it off with `ORT_DISABLE_TELEMETRY=1`, in `./vl` and in the agent's containers. If you call the packages in another way, set it yourself.
