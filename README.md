<p align="center">
  <img src="docs/images/banner.svg" alt="Sonic Brief — Recording, transcription and meeting analysis" width="100%">
</p>

<p align="center">
  Open-source recording, transcription, and meeting analysis. Built on Azure.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2563eb?style=flat-square" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/React-19-149eca?style=flat-square&amp;logo=react&amp;logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776ab?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/platform-Azure-0078d4?style=flat-square" alt="Azure platform">
</p>

<p align="center">
  <a href="#product-tour">Product tour</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

---

Sonic Brief brings recording, transcription, reusable templates, and AI analysis into one workspace. Capture meetings, organise files, and turn unstructured conversations into reports shaped around your team's workflows.

Use it as a foundation for team meetings, project reviews, interviews, and community consultations. You host the application and connect your own identity, storage, and AI services.

## Product tour

[Download the narrated product tour (MP4, 2 min 26 sec)](docs/videos/sonic-brief-tour.mp4?raw=true) to follow a fictional meeting from recording on desktop or mobile through to its transcript and written brief.

<img src="docs/images/product-tour.png" alt="Sonic Brief desktop file library alongside its mobile recording interface, using fictional meeting data" width="100%">

<p align="center"><sub>Real application screens, captured locally with fictional data. Features depend on permissions and configuration.</sub></p>

### Choose a template

Choose a service area and meeting type, or jump straight to a favourite. Templates bring a consistent structure to preparation, talking points, and analysis.

<img src="docs/images/01-choose-template.png" alt="Template selection with service areas and favourite meeting types" width="100%">

### Record a meeting

Record from the browser with session controls, microphone options, and template talking points. The responsive interface supports desktop and mobile use.

<img src="docs/images/02-record-desktop.png" alt="Desktop recording screen with session controls and talking points" width="100%">

### Manage your files

Find recordings in one library, filter by date or status, and open completed jobs to review transcripts and analysis. Share files with colleagues through the application's access controls.

<img src="docs/images/04-my-files.png" alt="File library showing fictional completed meetings with search, filters, and file actions" width="100%">

<details>
<summary><strong>View the mobile recording screen</strong></summary>
<br>
<p align="center"><img src="docs/images/03-record-mobile.png" alt="Mobile recording screen with microphone controls, talking points, and a large start button" width="320"></p>
</details>

## Transcription notes

Template editors can maintain transcription vocabulary in the Vocabulary tab.
In Forms, mark a short-answer or long-answer field with Use as transcription hints.
Names and terms entered in those fields are used when recording or uploading audio.
Use one term per line or separate terms with commas, up to 100 terms per list.
These hints supplement each other for fast transcription; batch transcription
keeps its existing behaviour. Hints improve recognition but do not assign names
to speakers or guarantee a spelling.

Standard Speech and MAI transcripts use the same grouping rules for recognised
words with timings: speaker changes, sentence endings, pauses of at least one
second, and limits of 30 words or 15 seconds per segment. Overlapping turns stay
separate. When usable word timings are unavailable, the original phrase text is
retained. New text transcripts include segment end times; existing transcripts
remain readable. The companion `_transcription.json` artifact retains the full
Speech response, including available word timings, under the recording's existing
storage and cleanup rules. Grouping does not correct model speaker attribution.

## Documentation

| I want to…                                 | Read                                                                                    |
| ------------------------------------------ | --------------------------------------------------------------------------------------- |
| Understand upload processing | [Processing architecture](docs/processing-and-upload-architecture.md) |
| Configure AI models and template arguments | [Model catalogue](docs/model-catalog.md)                                                |
| Set up Sonic Brief locally | [Get Started guide](docs/getting-started.md) |
| Work on the frontend | [Frontend reference](frontend_app/README.md) · [Quickstart](frontend_app/QUICKSTART.md) |
| Work on the API | [Backend reference](backend_app/README.md) · [Quickstart](backend_app/QUICKSTART.md) |
| Work on transcription and analysis | [Worker reference](az-func-audio/README.md) · [Quickstart](az-func-audio/QUICKSTART.md) |
| Contribute or reproduce screenshots        | [Contributor guide](CONTRIBUTING.md)                                                    |

## Contributing and support

Bug reports, documentation improvements, and focused pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md) for development checks and guidance on useful reports.

Use [GitHub issues](https://github.com/mitchellrevil/community-brief/issues) for bugs and feature requests. Include reproduction steps and sanitised diagnostics. Review AI-generated results before using or sharing them, and configure recording consent, retention, and access for your organisation's needs.

## Acknowledgements

Sonic Brief builds on the original [Azure-Samples transcription accelerator](https://github.com/Azure-Samples/sonic-brief). Thank you to its authors and contributors for the application foundation and architecture documentation.

## License

Released under the [MIT License](LICENSE). Azure and other connected services require your own accounts and may incur usage charges.
