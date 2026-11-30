# Transcription and analysis worker reference

The Azure Functions worker receives recording and reanalysis jobs and runs the Durable Functions processing workflow. Queue entry points are in `triggers/ingest.py`; orchestration and activities are in `workflows/`. Source extraction, evidence and brief generation live in `services/`, and persistent job and artifact operations live in `storage/`.

The `recording-processing` and `analysis-reprocess` triggers use the `audio` connection. The worker and [API](../backend_app/README.md) must agree on the recording container, Cosmos database and container prefix. Service settings live in `config.py`.

See the [worker quickstart](QUICKSTART.md) for Functions host setup and a local smoke check.
