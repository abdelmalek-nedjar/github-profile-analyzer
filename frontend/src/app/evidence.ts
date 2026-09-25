// the plate reads in plain words, not in tool names. the detail line comes from
// the arguments the model actually sent, so it says what was looked at.

const LABELS: Record<string, string> = {
  get_user_profile: "profile",
  list_repos: "repository list",
  get_repo_languages: "languages",
  get_dependency_files: "dependency files",
  get_readme: "readme",
  get_pinned_repos: "pinned",
  get_recent_activity: "recent activity",
  search_user_pull_requests: "pull requests",
};

export function label(tool: string): string {
  return LABELS[tool] ?? tool.replaceAll("_", " ");
}

export function detail(input: unknown): string {
  if (input === null || typeof input !== "object") return "";
  const args = input as Record<string, unknown>;

  if (typeof args.full_name === "string") return tail(args.full_name);
  if (Array.isArray(args.full_names)) {
    const names = args.full_names.filter((n): n is string => typeof n === "string");
    return names.length === 1 ? tail(names[0]) : `${names.length} repositories`;
  }
  // username is already the subject of the page, so repeating it says nothing
  return "";
}

function tail(fullName: string): string {
  const parts = fullName.split("/");
  return parts[parts.length - 1];
}
