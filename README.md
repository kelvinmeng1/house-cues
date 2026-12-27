# House Cues

Automatically set cues for dance music!

- **Hot cue A** on the first beat, which is also phrase 1.
- **Memory cues** on every other 16-measure phrase, named Phrase 2, Phrase 3 and so on. A phrase that starts together with a vocal cue has no cue of its own.
- **Hot cue B** where the vocals begin, and **hot cue C** where they end for good. Both stay empty when a track has no vocals.
- **Hot cues D to H** only for tracks with more phrases than rekordbox has memory cues.
- **Without vocal cues**, the phrases go on hot cues A to H in order, and any after the eighth on memory cues.

Tracks that already have cues are skipped, unless you choose to reset them. The app never touches your rekordbox library: it saves an XML file that you import yourself. All analysis happens on your computer.

**Note**: House Cues works only on music that is 4/4, and works best on music that sets each phrase sixteen measures long.

![The House Cues window](docs/window.png)

## Install

### Mac

Requires macOS 14 or later.

1. Download the zip for your Mac (Apple silicon or Intel) from the Releases page and open it.
2. Move **House Cues** to your Applications folder and open it.
3. Open **System Settings > Privacy & Security**, scroll down and press **Open Anyway**.

### Windows

Requires 64-bit Windows 10 or 11.

1. Download **House-Cues-Setup** from the Releases page and open it. It installs for your account only, so it needs no administrator password.
2. The app is not signed with a paid certificate, so Windows may say it protected your PC. Press **More info**, then **Run anyway**.
3. Open **House Cues** from the Start menu.

The window uses Microsoft Edge WebView2. Windows 11 has it, and the installer offers the download if it is missing.

## Use

1. In rekordbox, choose **File > Export Collection in xml format**. Export again whenever you have added or edited tracks, because importing the cues also brings back the track details from this file.
2. In House Cues, press **Open rekordbox XML** and pick a playlist. Tracks without cues are at the top.
3. Select tracks and press **Find cues**. On an Apple silicon Mac, a track takes about 10 to 30 seconds. Other computers use the processor, which can take from about one minute to more than five per track.
4. Check the result. Press a pad to jump to its cue, and an empty pad to set one. The arrow keys move the selected cue by a beat, or by a measure with Shift. Space plays.
5. Press **Export**.

On a Mac, the first time you use music from an external drive, macOS asks whether House Cues may read it. Press **Allow**. Without a paid Apple certificate, macOS may ask again after an update. If you pressed Don't Allow, change it in **System Settings > Privacy & Security > Files and Folders**.

### Import the cues into rekordbox

First time only:

1. Open **Preferences > View > Layout** and tick **rekordbox xml**.
2. In **Preferences > Advanced > Database**, set **Imported Library** to the file you saved.

Every time:

1. Press the refresh button beside **rekordbox xml** in the sidebar.
2. Open **rekordbox xml > Playlists > House Cues**.
3. Select all the tracks in the list, right-click them and choose **Import To Collection**.

Right-click the *tracks*, not the playlist. Since version 5.6.1, importing a playlist [does not update tracks you already have](https://www.mixo.dj/guides/rekordbox-xml-import-bug). Try one or two tracks first.

## Good to know

- **Cues are only as good as the beatgrid.** They land on rekordbox's own beats, so fix the grid first if it is off.
- **Phrases are not always 16 measures.** The app first tries 16 measures throughout, after a short intro if there is one. Only when the music clearly does not fit that does it follow the shorter and longer sections. A fill or drop-out right before a drop belongs to the phrase before it. The first phrase after the intro can be longer or shorter than 16 when the music changes there and the rest of the track counts from somewhere else. Tick **Make every phrase exactly 16 measures** to turn that off.
- **rekordbox keeps 10 memory cues per track.** With phrase 1 on pad A, that covers 11 phrases. Past that, the phrases with the biggest changes go on pads D to H. That makes room for 16 phrases, about 8 minutes at 124 BPM, or 18 without vocal cues. Beyond that, the least noticeable ones are left out.
- **rekordbox may have added a memory cue by itself.** Tick **Include tracks with only one memory cue** if it did. That cue is kept.
- **Vocals are optional.** Tick **Leave out vocal cues** for phrases only, on hot cues A to H in order. It takes only a few seconds per track.
- **You can start over on tracks that have cues.** Tick **Reset cues on tracks that have them** and select the tracks. Importing the export then replaces all their hot cues, memory cues and saved loops, so House Cues also saves the old ones in a second file, which you can import to get them back. Replacing on import was [measured on rekordbox 7.3.0 for Windows](https://github.com/fantuz/recordbox/issues/211). Try one track first.
- **Vocal detection makes mistakes.** Synths that sound like a voice can be marked, and very quiet or heavily chopped vocals can be missed. A few seconds of voice far away from the other vocals, such as a tag in the outro, are left out on purpose.
- **Audio files without rekordbox** can be added directly. The app then estimates the beatgrid, assuming a steady tempo between 110 and 140 BPM, so the XML route is more accurate.

## Without the window

```sh
housecues --xml library.xml --playlist "Folder / Name" --out "House Cues.xml"
```

Add `--no-vocals`, `--reset` or `--strict` for the same options as in the window.

## Develop

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python packaging/get_model.py                     # the vocal model, about 170 MB
python -m housecues
pytest && ruff check .
python3.13 packaging/build_mac.py --arch arm64   # makes dist/*.zip; on Linux, pip install ziglang first
python3.13 packaging/build_windows.py             # makes dist/House-Cues-Setup-*.exe; needs NSIS (makensis), on any system
```

Pushing a tag such as `v0.1.0` builds the Mac and Windows versions and publishes them as a release.

How it works: phrases come from comparing the music before and after every measure, then choosing where a run of 16-measure phrases fits those changes best, or a mix of lengths when that fits much better (`phrases.py`). Vocals come from separating the voice with [Demucs](https://github.com/facebookresearch/demucs) and finding where it is loud enough to matter (`vocals.py`). Demucs runs on the graphics chip of Apple silicon Macs through [demucs-mlx](https://github.com/ssmall256/demucs-mlx), and on the processor elsewhere through [an ONNX version](https://huggingface.co/StemSplitio/htdemucs-onnx).

## License

MIT. The bundled Demucs model is by Meta, also under the MIT license. House Cues is not affiliated with AlphaTheta or rekordbox.
