"""Typed GitHub responses.

A deliberate subset of each payload -- only the fields the analysis actually
uses. Additional models arrive alongside the tools that return them.
"""

from datetime import datetime

from pydantic import BaseModel, Field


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
