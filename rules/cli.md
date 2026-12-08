# CLI rules

These apply to a command-line tool that people run in a terminal or call from scripts.

## Help and version
- `--help` and `-h` print the usage, every command and option with one line each and at least one example, to
  stdout, and exit 0. Each subcommand has its own `--help`.
- `--version` prints the version from the one place the package defines it, and exits 0.
- A wrong or missing argument prints a short usage line and what was wrong to stderr, and exits 2.
- `--help` answers at once: nothing heavy is imported or fetched before the arguments are read.

## Exit codes and output
- Exit 0 on success, 1 on failure, 2 on a usage error; any other code is listed in the help text.
- Stopped with Ctrl-C, it stops cleanly, leaves no half-written file and exits 130.
- Results go to stdout; progress, warnings and errors go to stderr, so a pipe gets only results.
- A `--json` option (or similar) gives output a script can parse; its shape is documented and tested.
- No colour, spinners or progress bars when the stream is not a terminal, when `NO_COLOR` is set, or with `--quiet`.
- An error is one line saying what went wrong and what to do; a traceback shows only with `--verbose` or `--debug`.

## Prompts and input
- It never prompts when stdin is not a terminal: it fails with a message naming the flag that answers the question
  (`--yes`, `--name`), and exits 2.
- `-` as a file name reads stdin or writes stdout wherever a file is expected.
- A secret comes from an environment variable, a file or a prompt on a terminal, never from a flag value, which shows
  in the process list and the shell history.

## Config and environment
- Settings are read in one order, written in the help: flags, then environment variables, then the config file,
  then defaults.
- Environment variables share one prefix; the config file lives in the system's usual place (`$XDG_CONFIG_HOME` on
  Linux), and `--config` points elsewhere.
- A missing config file is fine; a broken one fails with its path and the line at fault.

## Destructive actions
- Deleting, overwriting or sending anything asks first on a terminal, and needs `--yes` or `--force` when not.
- `--dry-run` shows what would change and changes nothing.
- Nothing is touched outside the paths the person named; a path that escapes them (`..`, a link) is refused.
- A file is written to a temporary file beside it and then renamed, so a failure leaves the old file whole.

## Packaging
- The package declares the command as an entry point, and the README has one install line (`pipx install`,
  `npm install -g`, `brew install`, `go install` or the like) that works on a clean machine.
- Dependencies are pinned in a lock file, and the package installs on the oldest language version the README names.
- Paths are built with the language's path tools, so the tool runs on every system the README names.

## Before it counts as done
- Tests run the installed command as a separate process, not only its functions: `--help`, `--version`, a normal
  run, a usage error (exit 2) and a failure (exit 1), checking stdout, stderr and the exit code apart.
- A test runs it with stdin closed and no terminal: it does not hang, and it names the flag it needs.
- A test pipes stdout and finds no colour codes or progress text in it.
- A destructive command is tested with `--dry-run` (nothing changes), off a terminal without `--yes` (refused) and
  with it (done).
- A test interrupts a long write and finds the old file whole.
- The README's install line is run in a fresh virtual environment or container, and the command then runs.
