"""Prompts for the model that judges trajectories, in this project's own words.

The labels (five phases of a bug fix, four stages a failure can start at, ten purposes of a terminal
action) follow the analysis in arXiv 2609.20804; none of the wording is taken from the paper.
"""

SWE_TURN_PROMPT = """<instruction>
Below is the record of an agent trying to fix a bug in a code base. It is cut into turns. A turn is
one reply of the model, and it may hold several tool calls: files read, code edited, tests run.

Give every turn one label, the one that says what the turn was mainly for.

## The labels

- `L` = **Localize**. Looking for the place of the bug: reading files, searching, grepping.
        The turn is about WHERE in the code the fault lies.
- `R` = **Reproduce**. Making the bug show itself: writing or running a script, a piece of
        code or a test that triggers it, and looking at what comes out. The turn is about WHAT
        the bug does.
- `F` = **Fix**. Changing the project's own source so that the bug goes away.
        A file written only to trigger, test or check the bug is not a fix: label that R or V.
        Use F only for an edit meant to resolve the bug.
- `V` = **Verify**. Finding out whether the fix holds: running pytest, unittest or any other
        tests. Writing a new test file to check the fix belongs here too.
- `O` = **Other**. Whatever is left: installing things (pip, apt), git, moving or tidying
        files, changing folder (cd, pwd), odds and ends.

## How to choose
- First decide what each action in the turn was for, going by its purpose and not by the name
  of its tool:
 * a file read to learn how the code is built = L
 * test output read to learn whether the tests pass = V
 * a reproduction script run = R
 * repro.py or test_bug.py written to trigger the problem = R
 * test_fix.py written to check the fix = V
 * source edited so that it behaves differently and the bug is gone = F
- Then, when the actions of one turn have different purposes, the turn gets the one highest in
  this order:
 * F first: a turn with an edit meant to resolve the bug is an F turn
 * then V: a turn in which the fix is tested is a V turn
 * then R and L, which are both ways of exploring
 * O when none of the others fits
</instruction>

<trajectory>
{turns_json}
</trajectory>

<output_format>
The record above has {n_turns} turns, headed "Turn 1" to "Turn {n_turns}".
Answer with one JSON object and nothing else. Its keys are the turn numbers, as strings, and
each value is that turn's one-letter label. Every turn from "1" to "{n_turns}" must have its
key; leave none out.

For five turns the answer would look like this:
{"1": "L", "2": "R", "3": "F", "4": "V", "5": "O"}

Write no introduction, no remarks and no code fence: the JSON object alone.
</output_format>"""

FAILURE_STAGE_PROMPT = """<instruction>
A coding agent worked on a software issue and did NOT resolve it. Say at which stage of the work
it first went wrong. The stages come in this order:

  file_localization → line_localization → patch_implementation → verification

Name ONE stage: the earliest that the agent did not get right. Take the stages before it as done
well enough; the failure starts at the one you name.

Judge from what you are shown. The transcript may hold only the last turns of the run, with the
tools' results left out and long arguments cut. When the files of the accepted fix are not known
they are given as (unknown): then judge file_localization from the issue and the agent's patch.

## What each stage means
- `file_localization`: the agent never opened or edited the file or files that had to
                  change. The files the accepted fix changed are listed below to compare with.
- `line_localization`: it reached the right file or files, and never settled on the right
                  part of them: the function, the region, the lines.
- `patch_implementation`: its fix is wrong, unfinished, or covers too little of the problem.
- `verification`: its fix is about right, and the checking failed: tests never run, their
              result misread, or a change delivered that breaks other tests.

## Labels you may use
Choose exactly one of:
{labels}
</instruction>

<issue>
{issue}
</issue>

<gold_changed_files>
{gold_files}
</gold_changed_files>

<agent_patch>
{patch}
</agent_patch>

<agent_transcript>
{transcript}
</agent_transcript>

<output_format>
Answer with one JSON object and nothing else: no introduction, no remarks, no code fence.
{"label": "<one stage>", "reason": "<in brief: how far the agent got, and what went wrong there>"}
</output_format>"""

FAILURE_STAGES = ("file_localization", "line_localization", "patch_implementation",
                  "verification")

TERMINAL_ACTION_PROMPT = """<instruction>
Below is the record of a coding agent doing a Terminal Bench task. It works in a shell, most often in a Linux container, where it runs commands, installs what it needs and reads and writes files, until it stops or is stopped.

The record is a list of TURNS, each one reply of the model. A turn holds its ACTIONS, each a tool call; a turn may have none.

Give EVERY action one of the codes below, the one that says what the action was for. Go by what it was meant to achieve, not by the tool's name and not by the first word of a shell command.

## The codes
- `I` Inspect      Read what a file SAYS in order to understand it (read_file, cat, head, tail, hexdump, od, strings).
- `S` Search       Find out WHAT IS THERE: list a folder, or look for files or text (list_files, ls, find, grep, glob).
- `C` Create       Write a file that did not exist: a script, a config, an output (write_file to a path not used before).
- `M` Modify       Change a file that already exists (edit_file, sed -i, patch, or writing again a file the agent wrote earlier).
- `E` Environment  Install or build what the work depends on (pip, apt, conda or npm install, make, cmake, ./configure).
- `X` eXecute      Run the agent's OWN work so that it produces a result.
- `T` Test         Run a real test framework (pytest, unittest, cargo test, npm test, go test).
- `V` Verify       Check something ALREADY PRODUCED against what the task says success is.
- `N` Navigate     Move about the filesystem and do nothing else (cd or pwd on its own).
- `G` General      The rest: git, echo, shell plumbing over intermediate data (awk, sed, sort), cleaning up, odds and ends. A call that updates the plan is always G.

## How to choose
- Purpose before first word. Label what the action is FOR, not the program named first. `cd /work && python3 run.py` is X, because it runs the solution and the `cd` only gets it there. N is for an action whose whole point is moving: `cd /work` or `pwd` with nothing after it.
- One action, one label. Label each action by itself. The actions of one turn may have different purposes; do not give them all the turn's main one.
- X, T or V. X runs what the agent made in order to GET a result: its analysis script, its solution, a calculation in a heredoc. T runs a true test framework (pytest, unittest, cargo test, npm test, go test), the task's own test file included. V LOOKS AT something that exists already and holds it against the task's success condition: reading the answer file again to see that its format is right, comparing the output with the expected value. When one run both makes a result and checks it, choose X.
- C or M. C is a file that did not exist before the action. M is a change to one that did, whether the task came with it or the agent wrote it earlier: `edit_file`, `sed -i`, `patch`, or `write_file` over an existing path. When the record does not show whether the path existed, take a first write to it as C. A second version of the agent's script under a NEW name (analyze2.py after analyze.py) is still C.
- A heredoc is labelled by what its body does. `python3 << 'EOF' ... EOF` and `bash -c '...'` RUN code: when that code is the agent's own work producing a result, the action is X, and typing code in does not make it C. When the body's whole point is to write a file to a path it is C or M; `bash -c 'pytest'` is T and `bash -c 'cat config.yaml'` is I.
- E prepares; it does not answer. E is getting the environment ready: pip, apt, conda or npm install, make, cmake, ./configure, compiling a dependency someone else wrote. Compiling the agent's OWN program, when that program is what the task asks for, is X.
- A failure keeps its purpose. An action marked ERR gets the label of what it was TRYING to do: a `pip install` that failed is E, a solution script that crashed is X.
</instruction>

<trajectory>
{actions_block}
</trajectory>

<output_format>
The record above has {n_actions} actions, numbered "[1]" to "[{n_actions}]".

Answer with one JSON object and nothing else. It has one key for each ACTION, named "Turn1" to "Turn{n_actions}". The number in a key is the ACTION's number in square brackets, NOT the number in a "-- Turn N --" line, which only groups actions. Each value is an object of two fields, and their order matters:
  "Reason"  comes first: a single sentence of 20 words at most on what THIS action is for. Point to the command, path or tool that settles it, and do not just repeat a code's meaning. When one of the rules above settles it (purpose before first word; X, T or V; C or M; heredoc by its body; E prepares), say which.
  "Label"   comes second: the code your reason arrives at, which is one of "I", "S", "C", "M", "E", "X", "T", "V", "N", "G".
Work the reason out before the label, so that the label follows from it; a code chosen first and argued for afterwards is the wrong way round.
Every action from "Turn1" to "Turn{n_actions}" must have its key. Leave none out, and add none past "Turn{n_actions}".

For three actions the answer would look like this:
{"Turn1": {"Reason": "find /work -name '*.log' looks for which log files there are", "Label": "S"}, "Turn2": {"Reason": "cat config.yaml is read for what it says, to learn the settings", "Label": "I"}, "Turn3": {"Reason": "python3 run.py is the agent's own program, run for its result; purpose before first word", "Label": "X"}}

Write no introduction, no remarks and no code fence: the JSON object alone.
</output_format>"""

SWE_PHASES = {"L": "Localize", "R": "Reproduce", "F": "Fix", "V": "Verify", "O": "Other"}
TERMINAL_CODES = {"I": "Understand", "S": "Understand", "C": "Write code", "M": "Write code",
                  "E": "Write code", "X": "Verify", "T": "Verify", "V": "Verify", "N": "Other",
                  "G": "Other"}
