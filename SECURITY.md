# Security

## Reporting

Report a vulnerability privately through the repository's "Report a vulnerability" form (GitHub security
advisories), not in a public issue. Say what you ran, what happened and what you expected. You will get an answer
within a week.

## What the harness guards, and what it does not

- An agent's file tools are held to the workspace (symlinks included), reads come before writes, and commands go
  through allow, ask and deny rules: a command the rules would allow still asks when it names a path outside the
  workspace or a file that looks like a secret. `--approval auto` and `--yes` remove the asking: use them only on a repository
  and a machine where the agent's commands may run unattended. The harness is not a sandbox; for one, run it in a
  container (`--env docker`).
- A build's done-checks and final gate are commands from the plan and run as you. Read a plan before running it.
- The runner holds every git command to the repository's git config as it was when the run began (`config`,
  `config.worktree`, `info/`). If an agent, a check, a preview or a reviewer changes it, the run stops before git
  touches the working tree, and the next run refuses to start until the config is restored or you pass
  `--trust-git-config`. The fingerprint covers every setting in force and the file it came from, your
  own `~/.gitconfig` and included files too, so changing those mid-run stops the run as well. The runner never runs git inside a repository nested in the workspace. An allowed
  read-only git command of the agent's still runs whatever the repository's own `.git/config` names: a workspace
  unpacked from an archive that ships a `.git` folder is trusted like your own configuration. That goes for
  every file inside `.git`: git reads them as its own, wherever one links to, and may quote a line it cannot read.
  The same goes for the files git reads for itself in the working tree (`.gitattributes`, `.gitignore`,
  `.mailmap`, `.gitmodules`): a secret written into a file of such a name is not hidden by its folder's name.
- `web_fetch` asks separately (`web_fetch (local address)`) before reaching this machine or a private or
  link-local address, and follows no redirect to one, except back to the same local service you approved. Behind an HTTP proxy the harness cannot see what a
  name resolves to, so only addresses spelled as local are refused.
- A container (`--env docker`) runs with `no-new-privileges` and a limit of 4096 processes; set
  `LINTEL_DOCKER_OPTS` to replace these options. Its network is open unless the run asks for none, so anything
  the agent can read in the container it can send out. A command that times out is killed with its process
  group, and in a container by its tag; on the host a child that starts a session of its own escapes that kill.
- The eval verifier runs a task's hidden tests in the same process as the submission. It reports a submission
  that rebinds the verifier's names or a builtin, but a hostile submission can still forge a pass: treat a pass
  from code you do not trust as evidence, not proof.
- What counts as a secret is decided by a file's name, whatever the case of its letters: a hard link, or a file renamed by a command you approved,
  reads as an ordinary file.
- A command runs unasked only when it is one of the listed commands, named as it is, and the rules read
  every character of the line exactly as the shell does: plain words, single quotes, double quotes
  without `$`, a backtick or a guarding backslash, `|`, `||`, `;`, `&&`, and output sent to `/dev/null` or
  joined to another stream. Anything else is asked about, whatever the command: anything in front of it
  (an assignment, a keyword such as `!` or `time`, a wrapper such as `env`, `timeout`, `exec` or `command`;
  `command -v name` is the one exception), a path in place of its name, a backslash outside quotes, `#`,
  `$name`, `<`, a bracket, a brace or a parenthesis outside quotes, a lone `&`, `~`, a control character,
  an `rg` option outside ripgrep's own list, an unquoted `*` or `?` (which names the shell puts in its
  place is not known to the rules), output sent anywhere by `&>` or through a descriptor above 9, `ls`
  told to go into folders or through links, and `wc` given a file of names. The whole line is read this
  way, not each command of it on its own. A quoted name is looked at as written. `git status`, `diff`,
  `log` and `show` run unasked only with options from a short list and plain names: an option off the
  list (`--no-index`, `--stdin`, `-O`, `-L`, `-S`), a pathspec sign, a glob or a leading colon is asked about, an option that chooses commits to walk
  (`--all`, `-n`, `--since`) anywhere but on `git log`, a word that stands for several commits (`HEAD^@`),
  and so is a `--format` that checks a signature or runs `describe`. A `git` that runs unasked is told not
  to refresh its index file (`GIT_OPTIONAL_LOCKS=0`, `diff.autoRefreshIndex=false`) and, in a partial
  clone, not to fetch an object that was left out (`GIT_NO_LAZY_FETCH=1`, which git 2.45 and later obey). Git stays git all the
  same: with a split index it renews the time on its shared index file, and in a checked-out submodule it
  starts itself there to see what changed, under that submodule's own configuration.
- A git command that prints the lines of files it picks itself is put a question first. A `git diff` that
  would run unasked is asked for the names it would print (`--name-status`, so both names of a rename) and is
  asked about when one looks like a secret. A `git show` or `git log -p` walks commits, and which ones is
  not guessed: it is asked about when any commit a branch, a tag or a word of the command leads to ever held
  a secret-named file, even one deleted since, so in such a repository these two always ask. A word that
  stands for one file's bytes with no name (a tag on a blob, a folder named by its own id), `git show --all`, a question git cannot answer
  a `git diff` of three trees or more and a list too long to keep whole are asked about too. In history a
  secret is known by its name in plain letters of either case: a look-alike letter from another alphabet
  is another name to git. Forms that print names and counts only (`--stat`,
  `git status`, a plain `git log`) and a file named as written (`git show HEAD:README.md`) run without it.
- A search with `rg` in a command is asked about when a secret file lies anywhere under the folder it
  searches, hidden or not. Which files ripgrep skips depends on its globs, types and ignore rules, and
  one `!` line in `.ignore` brings a hidden file back, so that is not guessed. Search a folder that
  holds no secret file, or use the search tool, which leaves such files out itself. A listed program that
  `PATH` finds inside the workspace (an activated `.venv/bin` with a `git` in it) is asked about, since a
  task can put one there; a listed program is otherwise whichever one your `PATH` finds. When one is not
  installed, a line the rules would have run unasked is not run at all, approved or not: the tool says what
  is missing. The same holds when the shell cannot say where its programs are. A line that is asked about for
  its own sake runs as written once you approve it.
  `RIPGREP_CONFIG_PATH`
  is not passed to an agent's commands. Ripgrep opens the ignore files it finds by itself, wherever they
  link to: an unasked `rg` runs with `--no-ignore-messages`, so a line it cannot read is not printed, and
  `--debug` or `--trace`, which print such lines, are asked about.
- `lintel watch` is a read-only local page. It binds 127.0.0.1, refuses other host names unless `--allow-host`
  names them, refuses requests another site's page makes, and serves its own files through no link. It trusts the
  state folder it reads (`~/.local/state/lintel`, made for its owner alone): a build's records name the plan file
  whose titles and commands the page shows, so do not point it at a folder someone else can write. Do not put it
  on a public address: it has no sign-in, and it shows prompts, commands and file names from your builds.
  `--dev` adds the layout audit page and is for working on the page itself.
- Keys are read from the environment or `~/.config/lintel/env`. The harness itself never writes them to a run's
  folder or sends them to a model. Commands an agent runs, and a plan's done-checks, do not inherit them: the
  known provider variables, any `--api-key-env` name and every name in the env file are taken out of their
  environment (in a container they were never there). A key is sent only to the endpoint it belongs to:
  `OPENAI_BASE_URL` and `ANTHROPIC_BASE_URL` are ignored, a custom `--base-url` gets a key only when
  `--api-key-env` names one, and never over plain http except to this machine. What `ANTHROPIC_CUSTOM_HEADERS`
  holds goes to Anthropic's own endpoint only, and a named key shorter than 8 characters is refused, since it
  could not be cut out of an error message. The harness does not scrub what a
  tool prints: any other variable of your environment can be printed by a command, and tool output is kept as it
  came. Run folders hold prompts, tool output and file
  contents: treat them as you treat the repository they came from, and do not publish them unread.
