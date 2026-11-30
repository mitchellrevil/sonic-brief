# Transcription and analysis worker quickstart

Use Python 3.11 and Azure Functions Core Tools v4. From `az-func-audio/`:

```sh
python -m venv .venv
```

Activate with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash, then run:

```sh
python -m pip install -r requirements.txt
```

Create a local `local.settings.json` with `IsEncrypted` set to `false` and configuration under `Values`. Supply `AzureWebJobsStorage` for the Functions host and Durable Functions, `FUNCTIONS_WORKER_RUNTIME` set to `python`, and the `audio` connection for the worker queue triggers. Configure Cosmos, recording storage, Speech and model services for development. The [.env sample](.env.sample) illustrates service setting names, and [the worker config](config.py) defines how they are read. Match the API’s database, container prefix, storage and queues.

```sh
func start
```

Check that the host indexes `StartJobProcessing` and `StartJobReanalysis`. To exercise the flow, submit a fictional recording through the frontend and follow the job through the worker logs and **My Files**. Install `requirements-test.txt` and run `python -m pytest tests` for local worker tests.

See the [worker reference](README.md) for the processing flow.
