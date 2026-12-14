import io
import os
import sys
import stat

import pytest

from lintel_harness import cli, onboard
from lintel_harness.environments import base as envbase
from lintel_harness.environments.base import withheld_names


@pytest.fixture(autouse=True)
def docker_ready(monkeypatch):
    monkeypatch.setattr("lintel_harness.runtime.probe", lambda: {"status": "ready"})


def go(tmp_path, answers, env=None, which=lambda n: f"/bin/{n}", path=None, name="Ada"):
    if answers[-1] == "n":
        answers = [*answers[:-1], "", "", "n"]
    path = path or tmp_path / "cfg" / "env"
    out = io.StringIO()
    code = onboard.run(path, inp=io.StringIO("".join(a + "\n" for a in answers)), out=out,
                       env={} if env is None else env, which=which, name=name)
    return code, out.getvalue(), path


def test_a_first_welcome_saves_the_answers_for_this_account_only(tmp_path):
    code, said, path = go(tmp_path, ["3", "vendor/some-model", "sk-or-secret-123", "", "n"])
    assert code == (0, False)
    assert path.read_text().splitlines()[1:] == [
        "LINTEL_PROVIDER=openrouter", "LINTEL_MODEL=vendor/some-model",
        "LINTEL_EXECUTION=docker", "LINTEL_ACCESS=ask", "OPENROUTER_API_KEY=sk-or-secret-123"]
    assert path.read_text().startswith("# ")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) & 0o077 == 0
    assert "sk-or-secret" not in said and "\x1b" not in said
    assert "Welcome, Ada." in said and "lintel watch --demo --open" in said
    assert "http://127.0.0.1:8787" in said


def test_enter_keeps_what_the_file_says_and_every_other_line_stays(tmp_path):
    path = tmp_path / "env"
    path.write_text("# mine\nexport LINTEL_PROVIDER='anthropic'\nOTHER_TOKEN=x\n"
                    "LINTEL_MODEL=claude-sonnet-5-5\nLINTEL_PROVIDER=openai\n")
    code, said, _ = go(tmp_path, ["", "", "", "n"], path=path,
                       env={"ANTHROPIC_API_KEY": "k"})
    assert code == (0, False)
    assert path.read_text() == ("# mine\nLINTEL_PROVIDER=anthropic\nOTHER_TOKEN=x\n"
                                "LINTEL_MODEL=claude-sonnet-5-5\n"
                                "LINTEL_EXECUTION=docker\nLINTEL_ACCESS=ask\n")
    assert "ANTHROPIC_API_KEY" in said and "found" in said


def test_leaving_part_way_saves_nothing(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_MODEL=old\n")
    code, said, _ = go(tmp_path, ["2"], path=path)
    assert code == (1, False) and "Nothing saved." in said
    assert path.read_text() == "LINTEL_MODEL=old\n"


def test_a_server_of_your_own_asks_where_and_moving_away_forgets_it(tmp_path):
    code, said, path = go(tmp_path, ["5", "my-model", "ftp://nope", "", "", "", "n"])
    assert code == (0, False) and "an http:// or https:// address" in said
    assert "LINTEL_BASE_URL=" + onboard.LOCAL in path.read_text()
    code, _, _ = go(tmp_path, ["1", "", "", "n"], path=path)
    text = path.read_text()
    assert "LINTEL_BASE_URL" not in text and "LINTEL_PROVIDER=claude-code" in text
    assert "LINTEL_MODEL=" + onboard.CLAUDE in text


def test_an_address_set_by_hand_for_another_provider_is_left_alone(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=anthropic\nLINTEL_BASE_URL=https://proxy.example/v1\n")
    go(tmp_path, ["2", "", "", "", "n"], path=path, env={})
    assert "LINTEL_BASE_URL=https://proxy.example/v1" in path.read_text()


def test_house_rules_must_be_files_and_none_clears_them(tmp_path):
    rules = tmp_path / "rules.md"
    rules.write_text("be kind\n")
    code, said, path = go(tmp_path, ["1", "", str(tmp_path / "missing.md"), str(rules), "n"])
    assert code == (0, False) and "no file at" in said
    assert f"LINTEL_RULES={rules.resolve()}" in path.read_text()
    go(tmp_path, ["1", "", "", "n"], path=path)
    assert f"LINTEL_RULES={rules.resolve()}" in path.read_text()
    go(tmp_path, ["1", "", "none", "n"], path=path)
    assert "LINTEL_RULES" not in path.read_text()


def test_a_model_must_be_named_where_there_is_no_default(tmp_path):
    code, said, path = go(tmp_path, ["4", "", "has space", "gpt-x", "", "", "n"])
    assert code == (0, False) and said.count("a model id, with no spaces") == 2
    assert "LINTEL_MODEL=gpt-x" in path.read_text()


def test_the_default_choice_follows_what_is_installed(tmp_path):
    code, said, path = go(tmp_path, ["", "gpt-x", "", "n"], which=lambda n: None,
                          env={"OPENAI_API_KEY": "k"})
    assert code == (0, False) and "LINTEL_PROVIDER=openai" in path.read_text()
    assert "git is needed for builds" in said


def test_a_name_the_shell_sets_is_said_to_win(tmp_path):
    code, said, path = go(tmp_path, ["1", "", "", "n"], env={"LINTEL_MODEL": "shell-model"})
    assert "LINTEL_MODEL=shell-model" in path.read_text()
    code, said, path = go(tmp_path, ["1", "other-model", "", "n"],
                          env={"LINTEL_MODEL": "shell-model"}, path=path)
    assert code == (0, False) and "LINTEL_MODEL is also set in your shell" in said
    out = io.StringIO()
    onboard.run(path, inp=io.StringIO("1\nthird-model\n\n\n\nn\n"), out=out, name="",
                env={"LINTEL_MODEL": "other-model"}, from_file=["LINTEL_MODEL"])
    assert "also set in your shell" not in out.getvalue()
    assert "LINTEL_MODEL=third-model" in path.read_text()


def test_saving_through_a_link_keeps_the_link(tmp_path):
    real = tmp_path / "dotfiles" / "env"
    real.parent.mkdir()
    real.write_text("A=1\n")
    link = tmp_path / "env"
    link.symlink_to(real)
    onboard.save(link, {"B": "2"})
    assert link.is_symlink() and real.read_text() == "A=1\nB=2\n"
    with pytest.raises(ValueError):
        onboard.save(link, {"B": "two\nC=3"})
    assert real.read_text() == "A=1\nB=2\n"


def test_the_arrow_keys_pick_and_the_answer_folds_to_one_line(tmp_path):
    out = io.StringIO()
    t = onboard.Fancy(io.StringIO(), out, keys=["down", "down", "up", "x", "enter"])
    picked = t.pick("Which?", [onboard.Choice("a", "A"), onboard.Choice("b", "B"),
                               onboard.Choice("c", "C")], 0)
    assert picked == 1
    said = out.getvalue()
    assert said.count("\x1b[3F") == 3 and said.endswith("\x1b[4F\x1b[J\x1b[?25h")
    t = onboard.Fancy(io.StringIO(), out, keys=["up", "enter"])
    assert t.pick("Which?", [onboard.Choice("a", "A"), onboard.Choice("b", "B")], 0) == 1
    t = onboard.Fancy(io.StringIO(), out, keys=["3", "enter"])
    assert t.pick("Which?", [onboard.Choice(str(i), str(i)) for i in range(4)], 0) == 2
    for keys in (["down", "quit"], ["down"]):
        out = io.StringIO()
        with pytest.raises(onboard.Quit):
            onboard.Fancy(io.StringIO(), out, keys=keys).pick("Which?", [onboard.Choice("a", "A")], 0)
        assert out.getvalue().endswith("\x1b[?25h")


def test_a_terminal_gets_colour_unless_it_asks_for_none(tmp_path):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    assert type(onboard.terminal(io.StringIO(), io.StringIO(), {})) is onboard.Plain
    t = onboard.terminal(Tty(), Tty(), {})
    assert isinstance(t, onboard.Fancy) and t.colour
    assert not onboard.terminal(Tty(), Tty(), {"NO_COLOR": "1"}).colour
    assert type(onboard.terminal(Tty(), Tty(), {"TERM": "dumb"})) is onboard.Plain
    t = onboard.Fancy(io.StringIO(), io.StringIO(), colour=False)
    assert t.paint(onboard.TEAL, "x") == "x" and t._grad("abc") == "abc"


def test_the_whole_welcome_in_a_terminal_folds_each_answer(tmp_path):
    out = io.StringIO()
    t = onboard.Fancy(io.StringIO("\n\n"), out, keys=["enter", "enter", "enter", "n"], pause=lambda s: None,
                      secret=lambda p: "never-asked")
    code = onboard.run(tmp_path / "env", env={}, which=lambda n: "/x", term=t, name="")
    said = out.getvalue()
    assert code == (0, False)
    assert "Welcome. A few questions" in said and "You're set." in said
    assert said.count("\x1b[2F\x1b[J") == 2  # the model and the house rules, each folded


@pytest.mark.parametrize("term", ["dumb", "xterm-256color", None])
def test_the_bare_command_welcomes_only_a_first_time_in_a_terminal(tmp_path, monkeypatch, capsys, term):
    if term is None:
        monkeypatch.delenv("TERM", raising=False)
    else:
        monkeypatch.setenv("TERM", term)
    # The fake TTY has no file descriptor for raw input. Leave the returning-user menu.
    monkeypatch.setattr(onboard.Fancy, "keys", lambda self: (yield "quit"))
    monkeypatch.setattr(cli, "ENV_FILE", tmp_path / "env")
    ran = []
    monkeypatch.setattr(onboard, "run", lambda path, **k: ran.append(path) or (0, False))
    assert cli.main([]) == 0
    assert "First time here? lintel setup" in capsys.readouterr().out and ran == []
    monkeypatch.setattr("sys.stdin", type("T", (io.StringIO,), {"isatty": lambda s: True})())
    monkeypatch.setattr("sys.stdout", type("T", (io.StringIO,), {"isatty": lambda s: True})())
    assert cli.main([]) == 0 and ran == [tmp_path / "env"]
    (tmp_path / "env").write_text("A=1\n")
    assert cli.main([]) == 0 and len(ran) == 1
    assert "Welcome back" in sys.stdout.getvalue()


def test_setup_can_open_the_demo_at_the_end(monkeypatch):
    monkeypatch.setattr(onboard, "run", lambda path, **k: (0, True))
    seen = []
    monkeypatch.setattr(cli, "cmd_watch", lambda a: seen.append((a.demo, a.open)) or 0)
    assert cli.main(["setup"]) == 0 and seen == [(True, True)]


def test_the_settings_file_is_read_before_the_options_take_their_defaults(monkeypatch):
    monkeypatch.delenv("LINTEL_MODEL", raising=False)
    monkeypatch.setattr(cli, "load_env_file",
                        lambda *a, **k: monkeypatch.setenv("LINTEL_MODEL", "from-file") or [])
    seen = []
    monkeypatch.setattr(cli, "cmd_run", lambda a: seen.append(a.model) or 0)
    assert cli.main(["run", "-t", "x"]) == 0 and seen == ["from-file"]


def test_the_settings_reader_is_the_one_every_command_uses(tmp_path, monkeypatch):
    path = tmp_path / "env"
    path.write_text("# c\nexport A_FOR_TEST='1'\nB_FOR_TEST = \"2\"\nA_FOR_TEST=3\nnot a line\n")
    os.chmod(path, 0o600)
    assert onboard.parse_env(path.read_text()) == [("A_FOR_TEST", "1"), ("B_FOR_TEST", "2"),
                                                   ("A_FOR_TEST", "3")]


def test_ctrl_c_part_way_saves_nothing(tmp_path):
    class Stop(io.StringIO):
        def readline(self, *a):
            got = super().readline(*a)
            if not got:
                raise KeyboardInterrupt
            return got

    path = tmp_path / "env"
    out = io.StringIO()
    code = onboard.run(path, inp=Stop("1\n"), out=out, env={}, which=lambda n: "/x", name="")
    assert code == (130, False) and "Nothing saved." in out.getvalue() and not path.exists()


def test_keys_that_arrive_together_are_each_read():
    assert onboard.split_keys(b"\x1b[B\n") == ["down", "enter"]
    assert onboard.split_keys(b"jk3 \x1bOB") == ["down", "up", "3", "enter", "down"]
    assert onboard.split_keys(b"\x1b[1;5A\r") == ["enter"]
    assert onboard.split_keys(b"\x1b") == ["quit"] and onboard.split_keys(b"\x04") == ["quit"]


def test_a_key_typed_at_a_keyboard_is_hidden_whatever_the_screen(monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    for out, env in ((io.StringIO(), {}), (Tty(), {"TERM": "dumb"})):
        t = onboard.terminal(Tty(), out, env)
        assert type(t) is onboard.Plain and t._secret is not None
    assert onboard.terminal(io.StringIO(), Tty(), {})._secret is None
    asked = []
    monkeypatch.setattr("getpass.getpass", lambda p: asked.append(p) or "typed")
    t = onboard.terminal(Tty(), io.StringIO(), {})
    assert t.ask("Key?", secret=True) == "typed" and asked


def test_changing_provider_takes_out_the_old_ones_address(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=openrouter\nLINTEL_MODEL=a/b\n"
                    "LINTEL_BASE_URL=https://openrouter.ai/api/v1\nOPENROUTER_API_KEY=k\n")
    code, said, _ = go(tmp_path, ["4", "gpt-x", "", "", "n"], path=path)
    text = path.read_text()
    assert code == (0, False) and "LINTEL_BASE_URL" not in text and "OPENROUTER_API_KEY=k" in text
    assert "LINTEL_BASE_URL taken out" in said


def test_a_nickname_for_the_claude_command_does_not_go_to_the_api(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=claude-code\nLINTEL_MODEL=opus\n")
    go(tmp_path, ["1", "", "", "n"], path=path)
    assert "LINTEL_MODEL=opus" in path.read_text()
    go(tmp_path, ["2", "", "", "", "n"], path=path)
    assert f"LINTEL_MODEL={onboard.CLAUDE}" in path.read_text()
    path.write_text("LINTEL_PROVIDER=claude-code\nLINTEL_MODEL=claude-sonnet-5-5\n")
    go(tmp_path, ["2", "", "", "", "n"], path=path)
    assert "LINTEL_MODEL=claude-sonnet-5-5" in path.read_text()


def test_a_server_of_your_own_can_take_a_key_sent_only_safely(tmp_path):
    code, said, path = go(tmp_path, ["5", "m", "http://llm.example/v1", "sk-local", "", "", "n"])
    assert "a key goes over https" in said and "LINTEL_API_KEY_ENV" not in path.read_text()
    code, said, path = go(tmp_path, ["5", "m", "https://llm.example/v1", "sk-local", "", "n"],
                          path=path)
    text = path.read_text()
    assert "LINTEL_SERVER_KEY=sk-local" in text and "sk-local" not in said
    assert "LINTEL_API_KEY_ENV=LINTEL_SERVER_KEY" in text
    code, said, _ = go(tmp_path, ["", "", "", "", "n"], path=path)
    assert code == (0, False) and "found in LINTEL_SERVER_KEY" in said
    assert "LINTEL_API_KEY_ENV=LINTEL_SERVER_KEY" in path.read_text()
    go(tmp_path, ["1", "", "", "n"], path=path)
    text = path.read_text()
    assert "LINTEL_API_KEY_ENV" not in text and "LINTEL_BASE_URL" not in text


def test_an_empty_key_in_the_shell_is_not_a_key_found(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=openai\nLINTEL_MODEL=gpt-x\nOPENAI_API_KEY=from-file\n")
    code, said, _ = go(tmp_path, ["", "", "", "", "n"], path=path, env={"OPENAI_API_KEY": ""})
    assert code == (0, False) and "OPENAI_API_KEY: skipped" in said


def test_a_saved_key_name_goes_only_to_the_server_it_was_saved_with(monkeypatch):
    monkeypatch.setattr(envbase, "_withheld", set(envbase.PROVIDER_KEYS))
    def load(*a, **k):
        for name, value in (("LINTEL_PROVIDER", "local"), ("LINTEL_BASE_URL", "https://mine/v1"),
                            ("LINTEL_API_KEY_ENV", "MY_KEY")):
            monkeypatch.setenv(name, value)
        return []

    monkeypatch.setattr(cli, "load_env_file", load)
    seen = []
    monkeypatch.setattr(cli, "cmd_run", lambda a: seen.append(cli.model_config(a).api_key_env) or 0)
    for extra in ([], ["--provider", "openrouter"], ["--base-url", "https://other/v1"],
                  ["--api-key-env", "OTHER"]):
        assert cli.main(["run", "-t", "x", "--model", "m", *extra]) == 0
    assert seen == ["MY_KEY", None, None, "OTHER"]
    assert "MY_KEY" in withheld_names()


def test_an_address_the_shell_sets_does_not_take_the_files_key(monkeypatch):
    monkeypatch.setenv("LINTEL_BASE_URL", "https://second/v1")
    monkeypatch.setattr(cli, "FILED", {"LINTEL_BASE_URL": "https://first/v1",
                                       "LINTEL_API_KEY_ENV": "MY_KEY"})

    def load(*a, **k):
        monkeypatch.setenv("LINTEL_PROVIDER", "local")
        monkeypatch.setenv("LINTEL_API_KEY_ENV", "MY_KEY")
        return ["LINTEL_PROVIDER", "LINTEL_API_KEY_ENV"]  # the address was the shell's already

    monkeypatch.setattr(cli, "load_env_file", load)
    seen = []
    monkeypatch.setattr(cli, "cmd_run", lambda a: seen.append(cli.model_config(a).api_key_env) or 0)
    assert cli.main(["run", "-t", "x", "--model", "m"]) == 0 and seen == [None]


def test_a_password_in_a_servers_address_is_never_shown_nor_kept(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=local\nLINTEL_MODEL=m\n"
                    "LINTEL_BASE_URL=https://user:sk-gate@llm.example/v1\n")
    answers = ["", "", "", "http://u:p@llm.example/v1", "https://llm.example/v1", "", "", "n"]
    code, said, _ = go(tmp_path, answers, path=path)
    assert code == (0, False) and "sk-gate" not in said
    assert "the saved address holds a password" in said and "no name or password in it" in said
    assert "LINTEL_BASE_URL=https://llm.example/v1\n" in path.read_text()
    assert onboard._shown("http://h:1/a@b") == "http://h:1/a@b"
    assert onboard._shown("https://u:sk@h/v1") == "https://•••@h/v1"


def test_no_command_takes_an_address_that_holds_a_password(monkeypatch):
    monkeypatch.setattr(cli, "cmd_run", lambda a: cli.model_config(a) and 0)
    with pytest.raises(SystemExit, match="must not hold a name or password"):
        cli.main(["run", "-t", "x", "--provider", "local", "--model", "m",
                  "--base-url", "http://u:secret@llm.example/v1"])


def test_the_key_name_the_file_holds_is_withheld_even_when_the_shell_names_another(
        tmp_path, monkeypatch):
    monkeypatch.undo()  # every test runs with the loader switched off: this one is about it
    monkeypatch.setattr(envbase, "_withheld", set(envbase.PROVIDER_KEYS))
    monkeypatch.setenv("LINTEL_API_KEY_ENV", "SECOND_TOKEN")
    path = tmp_path / "env"
    path.write_text("LINTEL_API_KEY_ENV=FIRST_TOKEN\n")
    os.chmod(path, 0o600)
    assert cli.load_env_file(path) == []
    cli.withhold_named_key()
    assert {"FIRST_TOKEN", "SECOND_TOKEN"} <= withheld_names()


def test_a_new_address_for_the_server_asks_for_its_key_again(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=local\nLINTEL_MODEL=m\nLINTEL_BASE_URL=https://first/v1\n"
                    "LINTEL_API_KEY_ENV=LINTEL_SERVER_KEY\nLINTEL_SERVER_KEY=sk-first\n")
    code, said, _ = go(tmp_path, ["", "", "https://second/v1", "", "", "n"], path=path)
    assert code == (0, False) and "found in" not in said
    assert "LINTEL_API_KEY_ENV" not in path.read_text()


def test_a_provider_the_shell_sets_does_not_hide_the_files_old_server(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=local\nLINTEL_MODEL=m\nLINTEL_BASE_URL=https://first/v1\n"
                    "LINTEL_API_KEY_ENV=LINTEL_SERVER_KEY\nLINTEL_SERVER_KEY=sk-first\n")
    code, said, _ = go(tmp_path, ["", "gpt-x", "", "n"], path=path,
                       env={"LINTEL_PROVIDER": "openai", "OPENAI_API_KEY": "k"})
    text = path.read_text()
    assert code == (0, False) and "LINTEL_PROVIDER=openai" in text
    assert "LINTEL_BASE_URL" not in text and "LINTEL_API_KEY_ENV" not in text
    assert "taken out: it was set for local" in said


def test_the_same_address_in_the_shell_keeps_the_files_key(monkeypatch):
    monkeypatch.setenv("LINTEL_BASE_URL", "https://mine/v1")
    monkeypatch.setattr(cli, "FILED", {"LINTEL_BASE_URL": "https://mine/v1",
                                       "LINTEL_API_KEY_ENV": "MY_KEY"})

    def load(*a, **k):
        monkeypatch.setenv("LINTEL_PROVIDER", "local")
        monkeypatch.setenv("LINTEL_API_KEY_ENV", "MY_KEY")
        return ["LINTEL_PROVIDER", "LINTEL_API_KEY_ENV"]

    monkeypatch.setattr(cli, "load_env_file", load)
    seen = []
    monkeypatch.setattr(cli, "cmd_run", lambda a: seen.append(cli.model_config(a).api_key_env) or 0)
    assert cli.main(["run", "-t", "x", "--model", "m"]) == 0 and seen == ["MY_KEY"]


def test_a_new_key_never_hides_behind_one_the_shell_holds(tmp_path):
    code, said, path = go(tmp_path, ["5", "m", "https://second/v1", "new-server-key", "", "n"],
                          env={"LINTEL_SERVER_KEY": "old-server-key"})
    text = path.read_text()
    assert code == (0, False) and "LINTEL_SERVER_KEY_2=new-server-key" in text
    assert "LINTEL_API_KEY_ENV=LINTEL_SERVER_KEY_2" in text and "also set in your shell" not in said


def test_a_key_must_read_back_as_written_and_be_long_enough(tmp_path):
    code, said, path = go(tmp_path, ["3", "a/b", "short", "secret-with-quote'", "long-enough-key",
                                     "", "n"])
    assert code == (0, False) and said.count("8 characters or more") == 2
    assert "OPENROUTER_API_KEY=long-enough-key" in path.read_text()
    assert onboard.parse_env(path.read_text())[-1] == ("OPENROUTER_API_KEY", "long-enough-key")


def test_none_clears_the_files_rules_whatever_the_shell_says(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=claude-code\nLINTEL_RULES=/old/rules.md\n")
    code, _, _ = go(tmp_path, ["", "", "none", "n"], path=path, env={"LINTEL_RULES": ""})
    assert code == (0, False) and "LINTEL_RULES" not in path.read_text()


def test_only_a_well_formed_address_is_taken(tmp_path):
    code, said, path = go(tmp_path, ["5", "m", "https://[::1", "https://h:99999/v1", "https:///v1",
                                     "https://[::1]:8000/v1", "", "", "n"])
    assert code == (0, False) and said.count("an http:// or https:// address") == 3
    assert "LINTEL_BASE_URL=https://[::1]:8000/v1" in path.read_text()


def test_a_saved_address_with_a_password_is_taken_out_for_any_provider(tmp_path):
    path = tmp_path / "env"
    path.write_text("LINTEL_PROVIDER=anthropic\nLINTEL_BASE_URL=https://u:pw@proxy/v1\n")
    code, said, _ = go(tmp_path, ["", "", "", "", "n"], path=path, env={"ANTHROPIC_API_KEY": "k"})
    assert code == (0, False) and "LINTEL_BASE_URL" not in path.read_text()
    assert "taken out: it held a name or password" in said and "pw@" not in said


def test_a_long_token_is_a_key_too(tmp_path):
    token = "eyJ" + "a" * 2000
    code, _, path = go(tmp_path, ["3", "a/b", token, "", "n"])
    assert code == (0, False) and f"OPENROUTER_API_KEY={token}" in path.read_text()
