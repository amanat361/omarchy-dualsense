# DualSense GTA6 Style

![A DualSense controller next to the app wheel](preview.png)

Run your [Omarchy](https://omarchy.org) desktop from the couch with a PS5 controller: workspaces,
windows, dictation, a weapon-wheel app launcher, and a GTA-style Spotify radio.

## Install

    omarchy plugin add https://github.com/amanat361/omarchy-dualsense.git --enable

Plug in the controller and press **PS** for the button guide. You need Omarchy 4 and either
`ydotool` or `steam-devices` installed, so the plugin is allowed to type.

Dictation uses `voxtype` and the radio uses the Spotify app. Everything else works without them.

## Remove

    omarchy plugin remove amanat361.dualsense

## Make it yours

Paste this into Claude Code:

> Set up the Omarchy plugin in `~/.config/omarchy/plugins/amanat361.dualsense` for me. Read its code, then
> copy `config.example.json` to `config.json` and tweak it for my setup: put the apps I actually use on the
> wheel, turn the music I listen to into radio stations, and use my dictation tool of choice. Look around my
> machine for what you can, and ask me about the rest. Also add Claude Code hooks that run
> `omarchy-shell controller buzz done` when you finish and `omarchy-shell controller buzz ask` when you need
> my permission, so the controller rumbles.

Your `config.json` stays out of git, so updates won't touch it.

## Controls

| Button | Tap | Hold |
|---|---|---|
| Cross | Return | |
| Circle | Backspace | clear line |
| Square | dictate | |
| Triangle | Omarchy menu | |
| L1 / R1 | switch workspace | |
| L2 | | app wheel (right stick) |
| R2 | Tab | Super, see below |
| D-pad | arrow keys | left: radio |
| Left stick | focus windows | click: cancel dictation |
| Right stick | scroll | click: paste |
| Create | screenshot | pick an area |
| Options | Escape | |
| PS | button guide | pause the controller |

**Holding R2:** L1 / R1 carry the window to another workspace, left stick swaps windows, D-pad resizes,
Triangle is fullscreen, Circle closes, Square dictates and sends.

**In the radio:** L1 / R1 change station, L2 / R2 change band, Cross plays or pauses, Circle and Square skip.

**In T3 Code:** tap D-pad up / down for the previous / next thread, hold for normal arrows. Remap up, down
and right for any app under `apps` in `config.json`.

Hold PS to pause it before playing a game.

MIT licensed. A fan project, not affiliated with Rockstar Games or Sony.
