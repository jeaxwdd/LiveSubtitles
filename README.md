<div align="center">

<img src="docs/icon.webp" alt="" width="96">

# JeaxLiveSubtitles

**Live translated subtitles for any sound that plays on your PC.**

[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
[![Download](https://img.shields.io/github/v/release/jeaxwdd/LiveSubtitles?label=download)](https://github.com/jeaxwdd/LiveSubtitles/releases/latest)

[**Download for Windows**](https://github.com/jeaxwdd/LiveSubtitles/releases/latest/download/JeaxLiveSubtitles-Setup.exe) · [How to use it](#how-to-use-it) · [Which model?](#which-model) · [Privacy](#privacy) · [Türkçe](README.tr.md)

<img src="docs/demo.webp" alt="A NASA video in English with live Turkish and English subtitles" width="800">

</div>

JeaxLiveSubtitles listens to your PC's sound, recognises the speech and shows the translation on top of everything else: a video in the browser, a stream, a film, a call or a game in borderless mode. It is free and needs no account and no API key.

## Features

- **Two lines at once.** Your language on top, a second one below, or only one line.
- **Appears while people talk.** The text comes up before the sentence ends and is corrected when it is finished.
- **44 subtitle languages.** The spoken language is detected by itself and may change in the middle of a video.
- **Speech recognition on your PC.** Whisper runs locally. The best model uses your graphics card, whether it is AMD, Intel or NVIDIA.
- **Works offline.** Install a language pack and nothing leaves your PC.
- **Put it anywhere.** Drag the subtitles, change the width, size, font, colours, background and outline.
- **Clicks go through.** The subtitles never take the focus or block the mouse.
- **12 app languages:** English, Turkish, German, French, Spanish, Italian, Portuguese, Russian, Arabic, Chinese, Japanese and Korean.

## Screenshots

| Spanish | German | Japanese |
| :---: | :---: | :---: |
| <img src="docs/hero.webp" alt="Spanish and English subtitles over a photo of the moon behind the Lincoln Memorial" width="380"> | <img src="docs/german.webp" alt="German and English subtitles" width="285"> | <img src="docs/japanese.webp" alt="Japanese and English subtitles" width="285"> |

| Translate | Subtitles |
| :---: | :---: |
| <img src="docs/translate.webp" alt="The main page while translating" width="440"> | <img src="docs/subtitles.webp" alt="Position, size, font and style of the subtitles" width="440"> |
| **Models** | **Settings** |
| <img src="docs/models.webp" alt="Speech models and offline language packs" width="440"> | <img src="docs/settings.webp" alt="App language, shortcuts and PC details" width="440"> |

## How to use it

You need Windows 10 or 11 (64-bit).

1. Download [**JeaxLiveSubtitles-Setup.exe**](https://github.com/jeaxwdd/LiveSubtitles/releases/latest/download/JeaxLiveSubtitles-Setup.exe) (127 MB) and open it. It needs no administrator rights.
2. Choose your language in **Top line** and press **Start translating**. The first start downloads a speech model (75 to 145 MB).
3. Play a video. Drag the yellow box in the small screen to move the subtitles.

The setup has no paid code-signing certificate, so Windows SmartScreen may warn you. Choose **More info**, then **Run anyway**.

Do you not want to install anything? Download **JeaxLiveSubtitles-Portable.zip** from the [latest release](https://github.com/jeaxwdd/LiveSubtitles/releases/latest), unzip it and open `JeaxLiveSubtitles.exe`.

| Shortcut | What it does |
| --- | --- |
| `Ctrl+Alt+Shift+S` | Start or stop translating |
| `Ctrl+Alt+Shift+H` | Show or hide the subtitles |
| `Ctrl+Alt+Shift+D` | One or two lines |
| `Ctrl+Alt+Shift+P` | Change what you are watching: film, stream or lecture |
| `Ctrl+Alt+Shift+R` | Reset the position |

## Which model?

| Your PC | Speech recognition | Translation |
| --- | --- | --- |
| Graphics card with 6 GB or more, 16 GB of memory | **Best** (Whisper large-v3-turbo, 2.9 GB) | Language pack |
| Any other PC | **Automatic** (Whisper base or tiny) | Language pack |

Choose both on the **Models** page. A language pack is 100 to 500 MB and translates faster than the web. Languages without a pack are translated on the web.

**How fast is it?** On a Ryzen 5 5500 with an RX 6700 XT, the Best model and a language pack, the first words appear about 1 second after someone starts to speak, and the corrected sentence about 0.9 seconds after they stop. Speech has to be heard before it can be translated, so there is always a short delay.

## Good to know

- Machine translation makes mistakes, above all with names, slang and several people talking at once.
- Subtitles cannot appear over games in exclusive full screen. Use borderless window mode.
- Loud music can hide speech.
- The Best model uses about 1.3 GB of graphics memory and 1.5 GB of memory. If your game loses FPS, choose Basic.

## Privacy

- Sound never leaves your PC, and nothing is recorded.
- **Automatic** translates on your PC when a language pack is installed. Otherwise the recognised text goes to Google Translate, or to MyMemory if Google does not answer.
- **Web** always sends the text to those services. **Offline** never does.
- Models and packs are downloaded from Hugging Face and the Argos package server.
- Settings are kept in `%USERPROFILE%\.jeaxlive`. There is no account and no analytics.

## Run from source

```bat
git clone https://github.com/jeaxwdd/LiveSubtitles.git
cd LiveSubtitles
launcher.bat                  rem starts the app (Python 3.10 or later)
python tests\test_core.py     rem tests
build.bat                     rem builds the app and the setup
```

| File | What it does |
| --- | --- |
| `jeaxlive/audio_capture.py` | Records the system sound (WASAPI loopback), finds speech and cuts it into sentences |
| `jeaxlive/pipeline.py` | Sound to text to translation, always in the right order |
| `jeaxlive/engines.py` | Whisper, the local OPUS and Argos models, web translation |
| `jeaxlive/overlay.py` | The subtitle window |
| `jeaxlive/ui.py`, `widgets.py`, `i18n.py` | The app window |
| `locales/*.txt` | Texts of the app; each line is the translation of the same line in `tr.txt` |
| `setup/setup_wizard.py` | Setup and uninstaller |

The comments in the code are in Turkish.

## Licence

[MIT](LICENSE). Models and libraries have their own licences: see [THIRD_PARTY.md](THIRD_PARTY.md).
