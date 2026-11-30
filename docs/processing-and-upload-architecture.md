# How Sonic Brief processes uploaded files

The API accepts files and queues processing. The worker runs recording, document and mixed-file jobs through the same Durable Functions workflow.

## From upload to analysis

1. The [upload API](../backend_app/app/api/v1/routes/uploads.py) issues SAS URLs for direct Blob Storage uploads. The [upload workflow](../backend_app/app/services/uploads/upload_workflow_service.py) validates the file before admitting it to a single-file job or a [mixed-file draft](../backend_app/app/services/jobs/document_job_service.py).
2. The [queue triggers](../az-func-audio/triggers/ingest.py) start processing or reanalysis. The [orchestrators](../az-func-audio/workflows/orchestrators.py) coordinate file processing, evidence and brief generation. The [activities](../az-func-audio/workflows/activities.py) carry out the work.
3. The [source extractor](../az-func-audio/services/source_extractor.py) prepares text from uploaded documents or Speech results. The [evidence builder](../az-func-audio/services/evidence_builder.py) prepares evidence for the model. File contents and signed URLs stay in storage and are read by activities.
4. The [brief generator](../az-func-audio/services/brief_generator.py) applies the selected template to the available evidence. The [job store](../az-func-audio/storage/job_store.py) manages job progress and commits results, with the [artifact store](../az-func-audio/storage/artifact_store.py) handling Blob Storage.
5. The owner can follow progress and open the resulting transcript and analysis in **My Files**. Reanalysis enters through the separate `analysis-reprocess` queue.

The worker exposes readiness through [its health trigger](../az-func-audio/triggers/health.py). Use the [worker quickstart](../az-func-audio/QUICKSTART.md) to run it locally.
