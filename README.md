# Peanut Forge

A desktop app for Linux that drives the Peanuts Native PC builder (`peanuts/docs/BUILDER.md`) from a GUI and pushes
the result to your handheld over **wireless adb**, then talks to Peanut's **ADB control** (`peanuts/docs/CONTROL.md`).

GTK 4 + libadwaita, Python, standard library only. Packaged as a Flatpak.

<img width="1061" height="749" alt="image" src="https://github.com/user-attachments/assets/d614698c-f0c1-474b-b362-4e7006c4ce5a" />
<img width="1061" height="749" alt="image" src="https://github.com/user-attachments/assets/b1c2d5f7-14b1-45e8-8469-1cdcfcb47ae9" />


## AI Disclosure
This program was 100% coded by Claude, and may have issues

Peanuts Native is primarily an AI-Assisted project, and provides great "drag and drop AI instructions" on their repo,

I decided to give these instructions a try, and it came out great enough I'd like to share it publicly 

## Flow
1. **Setup**: import the Peanuts source zip, pick your own `prod.keys` (copied to a private 0600 file, never logged),
   and install the toolchain (Python 3.14 env, cmake/gcc/zlib, .NET SDK 10.0.114, adb). All of it goes in the app's own data folder.
2. **Game**: add files, dump folders, or a whole Switch folder (scanned recursively). Updates and DLC are matched to their
   base game by title ID. Each game gets a status (New, Already built, Update available, Not supported, Phone only,
   Version not listed, Base missing) and a checkbox; "Only new" selects what isn't in the output folder yet.
   Support is read from the imported source (`dm/games/<id>/game.tsv`, the builder's own PC tables), never hard-coded.
3. **Build**: one builder run per selected game, in order; a game that can't be built or fails is recorded and the rest
   continue. Import, Pack, Push with live progress, a results list and the full log. The builder runs without `--push`; the app pushes itself
   with the source's own `push-pack.py` so it can use the adb connection it manages.
4. **Device**: pair and connect over Wi-Fi (or find the phone via mDNS), choose the Peanuts package, and use ADB control:
   rescan library, open a game's page, play, stop, build on the phone. After a push the app rescans and reports whether
   the game shows as `ready`.

## How versions are checked
The app reads each file's real title ID, kind and version with the importer's `probe` (the same thing the builder trusts),
so file names don't matter. The importer is built once automatically (needs keys and the build tools); results are cached.
A game is skipped for its version only when that was read from the files. If a game has several updates and the newest isn't
a build the profile lists, the newest listed one is passed as `--update`. A `[vN]` file-name tag is only a hint and never blocks.

## Run from source
    sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1     # or your distro's equivalent
    ./run-dev.sh

## Flatpak
    flatpak install flathub org.gnome.Platform//48 org.gnome.Sdk//48
    ./packaging/build-flatpak.sh
USB adb is off by default: `flatpak override --user --device=all io.github.peanutforge.PeanutForge`.

## Tests
    python3 -m unittest tests.test_backend tests.test_batch     # fake adb, fake builder; PEANUTS_ZIP=<zip> also tests the real source import
    xvfb-run -a python3 tests/shoot.py /tmp/shots run   # screenshots of every page

## Not verified
The .NET SDK install, a full game build, a real phone, and the Flatpak build itself (see the notes in the chat).
