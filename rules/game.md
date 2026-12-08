# Game rules

These apply to a game that runs in the browser; `pack:screens` applies to its page and the screens around play.

## The loop
- Game state updates at a fixed step (for example 60 times a second) from an accumulator; drawing runs on
  `requestAnimationFrame` and only reads state.
- A long gap (a hidden tab, a slow frame) is capped at a few steps, so the game never jumps ahead or falls behind
  for good.
- Game logic is plain code with no drawing or page access inside it, so tests run it without a browser.
- Randomness comes from one seeded generator; the same seed and inputs give the same run.

## Input
- Every action works from the keyboard (arrows and WASD, Space or Enter to act, Escape or P to pause) and from touch.
- Touch controls are on screen, 48px or larger, placed for thumbs, and shown only on touch devices.
- Events only record input; the update step reads it. Nothing in the game moves straight from an event.
- While playing, arrows and Space do not scroll the page, and the play area has `touch-action: none`.
- Nothing needs hover or a right click.

## Pause, restart and the end
- A pause button on screen, Escape and P all pause; the game also pauses when the tab is hidden or loses focus.
- Time spent paused never reaches the update step, so resuming starts with no jump.
- Restart is offered from pause and from the end screen and gives exactly the state of a fresh start.
- The end screen shows the score, the best score and a one-tap way to play again.

## Sound
- No sound plays until the player taps or presses a key; the audio context is created or resumed inside that event.
- A mute button is always on screen, M toggles it, and the choice is remembered.
- Nothing the player needs is sound only: every sound cue has something to see.

## Saving
- Progress, best scores and settings are saved in `localStorage` under one key with a version number.
- A missing, old or broken save is set aside, the game starts fresh, and nothing throws.
- "Reset progress" in the settings asks once more before it clears.

## Difficulty and learning
- Difficulty (speed, spawn rate, number of enemies, time limits) comes from one table by level or time, in one file.
- No step of the table is easier than the one before it.
- How to play is a few lines (the goal and the controls) on the start screen or one tap from it, showing keys on a
  keyboard device and gestures on a touch one.

## On a phone
- The play area scales to the screen and keeps its proportions; the canvas draws at the device's pixel ratio.
- Portrait and landscape both work, or the game asks plainly to turn the phone and stays paused until it is.
- All art and sound load before play, with a progress line; nothing is fetched mid-level.
- Under reduced motion there is no screen shake; nothing flashes more than three times a second.
- The page has one h1 (the game's name); the canvas has a text label, and the score and the end of a game are also
  page text in an `aria-live` region.

## Original work
- The name, characters, art, music, sound effects, levels and story are made for this game. Nothing copies an
  existing game's name, characters, art, music or levels, even as a tribute.
- The notes file records how the name was checked against existing games; if it could not be checked, the owner is
  told before launch.
- Any asset or font not made for the game has a licence that allows the use, listed in a credits file with its source.

## Before it counts as done
- The screen rules' done-check passes on the start screen, the how-to-play and the end screen.
- A test steps the update with 60 Hz and 120 Hz frame times and gets the same state after one simulated second.
- A test compares the state after restart with a fresh start and finds them equal.
- A test loads a missing, an old-version and a broken save; each starts the game without an error.
- A test walks the difficulty table; a scripted run of recorded inputs clears the first stage.
- A person plays once with the keyboard and once with touch at 390px in a real browser: pause, resume, mute, restart.
- After the tab is hidden for ten seconds and shown again, the game is paused and nothing has moved.
- No sound plays before the first tap, and mute holds after a reload.
- The credits file lists every asset not made for the game, and the notes file records the name check.
