# typed GitHub responses.


from datetime import datetime

from pydantic import AliasPath, BaseModel, Field


class UserProfile(BaseModel):
    login: str
    name: str | None = None
    bio: str | None = None
    company: str | None = None
    location: str | None = None
    blog: str | None = None
    followers: int = 0
    following: int = 0
    public_repos: int = 0
    created_at: datetime
    updated_at: datetime | None = None
    html_url: str


class Repo(BaseModel):
    name: str
    full_name: str
    description: str | None = None
    language: str | None = None
    topics: list[str] = Field(default_factory=list)
    stargazers_count: int = 0
    forks_count: int = 0
    fork: bool = False
    archived: bool = False
    created_at: datetime
    pushed_at: datetime | None = None
    html_url: str


class ActivityEvent(BaseModel):
    # one entry from `/users/{u}/events/public`.
    type: str
    repo_name: str = Field(validation_alias=AliasPath("repo", "name"))
    created_at: datetime


class PinnedRepo(BaseModel):
    name: str
    description: str | None = None
    url: str
    stargazer_count: int = 0
    language: str | None = None
    topics: list[str] = Field(default_factory=list)

    # you can pin anyone's repository. swyxio pins smol-ai/developer, and the
    # bare name made the analysis credit it to him. the owner is in the url.
    @property
    def full_name(self) -> str:
        # scheme, host, owner, name -- anything shorter is not a repo url
        parts = [p for p in self.url.split("/") if p]
        return "/".join(parts[-2:]) if len(parts) >= 4 else self.name


class PullRequestSummary(BaseModel):
    # pull request the user authored, from `/search/issues`.

    title: str
    repo: str
    state: str
    merged: bool = False
    created_at: datetime
    html_url: str
