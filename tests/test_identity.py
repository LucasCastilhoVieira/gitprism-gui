"""Repository identity (user.name / user.email)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.identity import IdentityError, IdentityService, validate_identity
from gitprism.git.runner import GitRunner
from tests.conftest import GIT, git


@pytest.fixture(autouse=True)
def isolated_global_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway global config so the tests never read or write the real one."""
    config = tmp_path / "global.gitconfig"
    config.write_text("[user]\n\tname = Global Nome\n\temail = global@example.com\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return config


def identity_for(repo: Path) -> IdentityService:
    return IdentityService(GitRunner(GIT, repo))


def test_read_shows_local_inherited_and_effective(repo: Path) -> None:
    info = identity_for(repo).read()  # the `repo` fixture sets a local identity
    assert (info.local.name, info.local.email) == ("Teste", "teste@example.com")
    assert (info.inherited.name, info.inherited.email) == ("Global Nome", "global@example.com")
    assert (info.effective.name, info.effective.email) == ("Teste", "teste@example.com")


def test_save_local_never_touches_the_global_file(repo: Path, isolated_global_config: Path) -> None:
    before = isolated_global_config.read_text()
    saved = identity_for(repo).save_local("  Ana Souza ", " ana@empresa.com ")
    assert (saved.name, saved.email) == ("Ana Souza", "ana@empresa.com")
    assert git(repo, "config", "--local", "user.name").strip() == "Ana Souza"
    assert git(repo, "config", "--local", "user.email").strip() == "ana@empresa.com"
    assert isolated_global_config.read_text() == before


def test_saved_identity_is_used_by_the_next_commit(committed_repo: Path) -> None:
    identity_for(committed_repo).save_local("Bia", "bia@empresa.com")
    (committed_repo / "n.txt").write_text("n\n")
    git(committed_repo, "add", "n.txt")
    git(committed_repo, "commit", "-q", "-m", "novo")
    assert git(committed_repo, "log", "-1", "--format=%an <%ae>").strip() == "Bia <bia@empresa.com>"


def test_clear_local_falls_back_to_global(repo: Path) -> None:
    service = identity_for(repo)
    service.clear_local()
    info = service.read()
    assert not info.local.name and not info.local.email
    assert (info.effective.name, info.effective.email) == ("Global Nome", "global@example.com")
    service.clear_local()  # nothing left to remove: not an error


def test_inherited_value_is_reported_even_when_overridden(repo: Path) -> None:
    git(repo, "config", "--local", "user.name", "Só Local")
    info = identity_for(repo).read()
    assert info.inherited.name == "Global Nome" and info.effective.name == "Só Local"


def test_missing_identity_everywhere(
    repo: Path, isolated_global_config: Path
) -> None:
    isolated_global_config.write_text("")
    service = identity_for(repo)
    service.clear_local()
    info = service.read()
    assert not info.effective.complete and not info.inherited.complete
    service.save_local("Só", "so@x.org")
    assert service.read().effective.complete


@pytest.mark.parametrize(
    ("name", "email", "text"),
    [
        ("", "a@b.c", "nome"),
        ("   ", "a@b.c", "nome"),
        ("Ana", "", "e-mail"),
        ("Ana", "sem-arroba", "inválido"),
        ("Ana", "a b@c.d", "inválido"),
        ("Ana", "<a@b.c>", "inválido"),
        ("Ana\nBia", "a@b.c", "quebras"),
        ("Ana\x00", "a@b.c", "quebras"),
        ("A" * 201, "a@b.c", "longo"),
        ("Ana", "a@b.c\nX", "inválido"),
    ],
)
def test_validation_rejects(name: str, email: str, text: str) -> None:
    with pytest.raises(IdentityError, match=text):
        validate_identity(name, email)


def test_invalid_values_never_reach_git(repo: Path) -> None:
    with pytest.raises(IdentityError):
        identity_for(repo).save_local("Novo", "ruim")
    assert git(repo, "config", "--local", "user.name").strip() == "Teste"


def test_name_starting_with_dash_is_stored_literally(repo: Path) -> None:
    identity_for(repo).save_local("-n Ana", "a@b.c")
    assert git(repo, "config", "--local", "user.name").strip() == "-n Ana"
