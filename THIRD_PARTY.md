# Third-party software and models

The code of JeaxLiveSubtitles is under the [MIT licence](LICENSE). It uses the parts below, each under its own licence.

**In the Windows app:** Python (PSF), Tcl/Tk (BSD-style), faster-whisper (MIT) with the Silero VAD model (MIT), CTranslate2 (MIT), ONNX Runtime with DirectML (MIT; DirectML has Microsoft's own terms), PyAV (BSD) with [FFmpeg](https://ffmpeg.org) and its codec libraries, some of them GPL ([sources and build files](https://github.com/PyAV-Org/pyav-ffmpeg)), SentencePiece (Apache-2.0), NumPy (BSD), SoundCard (BSD), psutil (BSD), HTTPX (BSD), ONNX (Apache-2.0), Hugging Face Hub (Apache-2.0). PyInstaller builds the EXE.

**Downloaded when you need them:**

- Speech recognition: [Whisper](https://github.com/openai/whisper) by OpenAI (MIT), in the CTranslate2 versions by [Systran](https://huggingface.co/Systran) and [Mobius Labs](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo)
- English ↔ Turkish: [OPUS-MT tc-big](https://huggingface.co/Helsinki-NLP) by the University of Helsinki (CC BY 4.0), converted to CTranslate2
- Other language packs: [Argos Translate](https://github.com/argosopentech/argos-translate); each package has its own licence

**Web translation:** Google Translate and MyMemory, under their own terms. JeaxLiveSubtitles is independent and not made or endorsed by them.

**Pictures:** the video in the screenshots is [ScienceCasts: A Supermoon Trilogy](https://commons.wikimedia.org/wiki/File:ScienceCasts-_A_Supermoon_Trilogy.webm) by NASA, public domain, with photographs by Bill Ingalls (NASA). NASA does not endorse this app.
