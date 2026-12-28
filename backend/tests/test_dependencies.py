# library names read out of each kind of dependency file

import pytest

from app.github import dependencies


def test_package_json_keeps_names_and_which_group_they_are_in():
    text = """{
        "name": "app", "description": "long words", "scripts": {"build": "next build"},
        "dependencies": {"react": "^18.2.0", "next": "^14.0.0"},
        "devDependencies": {"vitest": "^1.0.0"}
    }"""
    assert dependencies.summarise("package.json", text) == (
        "dependencies: react, next\ndevDependencies: vitest"
    )


def test_requirements_drop_versions_comments_and_options():
    text = "\n".join([
        "# web",
        "django>=5.0",
        "uvicorn[standard]==0.30  # server",
        "torch @ https://example.com/torch.whl",
        "",
        "-r base.txt",
        "-e .",
    ])
    assert dependencies.summarise("requirements.txt", text) == (
        "dependencies: django, uvicorn, torch"
    )


def test_requirements_keep_a_bare_link_whole():
    # the name is somewhere inside it, and "git" is not the name
    link = "git+https://github.com/openai/CLIP.git"
    assert dependencies.summarise("requirements.txt", link) == f"dependencies: {link}"


def test_a_byte_order_mark_does_not_hide_the_first_name():
    # windows editors write one, and it is invisible in every diff
    assert dependencies.summarise("requirements.txt", "\ufeffflask\n") == "dependencies: flask"
    assert dependencies.summarise("package.json", '\ufeff{"dependencies": {"vue": "3"}}') == (
        "dependencies: vue"
    )


def test_pyproject_reads_the_standard_tables():
    text = """
        [project]
        dependencies = ["fastapi>=0.115", "httpx"]
        [project.optional-dependencies]
        docs = ["mkdocs"]
        [dependency-groups]
        dev = ["pytest>=8", {include-group = "lint"}]
        lint = ["ruff"]
    """
    assert dependencies.summarise("pyproject.toml", text) == (
        "dependencies: fastapi, httpx\ndocs: mkdocs\ndev: pytest\nlint: ruff"
    )


def test_pyproject_reads_poetry_and_skips_python_itself():
    text = """
        [tool.poetry.dependencies]
        python = "^3.12"
        flask = "^3.0"
        [tool.poetry.group.dev.dependencies]
        black = "*"
    """
    assert dependencies.summarise("pyproject.toml", text) == "dependencies: flask\ndev: black"


def test_go_mod_skips_what_was_only_pulled_in_by_something_else():
    text = "\n".join([
        "module example.com/me/app",
        "go 1.22",
        "require github.com/spf13/cobra v1.8.0",
        "require (",
        "\tgithub.com/gin-gonic/gin v1.9.1",
        "\tgolang.org/x/net v0.10.0 // indirect",
        ")",
        "replace github.com/a/b => github.com/c/b v1.0.0",
    ])
    assert dependencies.summarise("go.mod", text) == (
        "dependencies: github.com/spf13/cobra, github.com/gin-gonic/gin"
    )


def test_cargo_reads_its_own_and_its_workspace_dependencies():
    text = """
        [dependencies]
        serde = { version = "1", features = ["derive"] }
        [dev-dependencies]
        criterion = "0.5"
        [workspace.dependencies]
        tokio = "1"
    """
    assert dependencies.summarise("Cargo.toml", text) == (
        "dependencies: serde, tokio\ndev-dependencies: criterion"
    )


@pytest.mark.parametrize("name, text", [
    ("package.json", '{"name": "app"}'),
    ("pyproject.toml", "[tool.ruff]\nline-length = 100"),
    ("requirements.txt", "# nothing yet\n"),
])
def test_a_file_with_none_says_so(name, text):
    # blank would read as a lookup that went wrong
    assert dependencies.summarise(name, text) == dependencies.NONE_LISTED


@pytest.mark.parametrize("name, text", [
    ("package.json", "{not json"),
    ("package.json", '["a list"]'),
    ("package.json", '{"dependencies": 3}'),
    ("pyproject.toml", "= broken"),
    ("pyproject.toml", 'project = "a string"'),
])
def test_an_unreadable_file_is_none_rather_than_empty(name, text):
    assert dependencies.summarise(name, text) is None
