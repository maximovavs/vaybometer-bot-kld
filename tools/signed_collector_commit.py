"""Commit only collector outputs with GitHub's signed commit mutation.

No local commit/push, no retry of a mutation, no credential/response logging.
The checkout SHA is the compare-and-swap base; concurrent updates fail closed.
"""
from __future__ import annotations

import argparse
import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib import error, request

REPOSITORY = "maximovavs/vaybometer-bot-kld"
BRANCH = "main"
API = "https://api.github.com"
REPO_API = f"/repos/{REPOSITORY}"
ALLOWLIST = {
    "safecast": ("data/safecast_kaliningrad.json",),
    "schumann": ("schumann_hourly.json", "schumann_amp_48h.png", "schumann_amp_7d.png"),
}
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
WORKFLOW = {
    "safecast": "collect_safecast.yml",
    "schumann": "collect_schumann.yml",
}
MUTATION = """mutation SignedCollector($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}"""


class CollectorError(RuntimeError):
    """Only fixed, non-sensitive diagnostic codes may be emitted."""


def require(condition, code):
    if not condition:
        raise CollectorError(code)


def oid(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def blob_oid(payload):
    return hashlib.sha1(b"blob " + str(len(payload)).encode("ascii") + b"\0" + payload).hexdigest()


@dataclass(frozen=True)
class Change:
    path: str
    payload: bytes
    status: str


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubTransport:
    def __init__(self, token, opener=None):
        require(isinstance(token, str) and bool(token.strip()) and not any(c.isspace() for c in token),
                "MISSING_OR_INVALID_TOKEN")
        self._token = token
        self._opener = opener if opener is not None else request.build_opener(NoRedirect())

    def _json(self, method, path, body=None):
        # No caller-supplied host, redirects or response URLs are followed.
        require((method == "POST" and path == "/graphql") or
                (method == "GET" and (path == f"{REPO_API}/git/ref/heads/{BRANCH}" or
                 re.fullmatch(re.escape(REPO_API) + r"/(commits|git/blobs)/[0-9a-f]{40}", path) or
                 re.fullmatch(re.escape(REPO_API) + r"/git/trees/[0-9a-f]{40}\?recursive=1", path))),
                "INVALID_API_ROUTE")
        headers = {"Authorization": f"Bearer {self._token}",
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "vaybometer-signed-collector-r1"}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
        try:
            req = request.Request(API + path, data=payload, headers=headers, method=method)
            with self._opener.open(req, timeout=30) as resp:
                require(resp.status == 200, "UNEXPECTED_HTTP_STATUS")
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                require(len(raw) <= MAX_RESPONSE_BYTES, "RESPONSE_TOO_LARGE")
            value = json.loads(raw)
        except CollectorError:
            raise
        except error.HTTPError as exc:
            # No exception message/body: it may contain request metadata.
            raise CollectorError(f"HTTP_{exc.code}") from None
        except (OSError, ValueError, UnicodeError, TypeError):
            raise CollectorError("TRANSPORT_OR_INVALID_JSON") from None
        require(isinstance(value, dict), "INVALID_RESPONSE_TYPE")
        return value

    def head(self):
        data = self._json("GET", f"{REPO_API}/git/ref/heads/{BRANCH}")
        obj = data.get("object")
        require(data.get("ref") == f"refs/heads/{BRANCH}" and isinstance(obj, dict)
                and obj.get("type") == "commit" and oid(obj.get("sha")), "INVALID_HEAD_RESPONSE")
        return obj["sha"]

    def create(self, base, changes, message):
        value = self._json("POST", "/graphql", {
            "query": MUTATION,
            "variables": {"input": {
                "branch": {"repositoryNameWithOwner": REPOSITORY, "branchName": BRANCH},
                "expectedHeadOid": base,
                "message": {"headline": message},
                "fileChanges": {"additions": [
                    {"path": c.path, "contents": base64.b64encode(c.payload).decode("ascii")}
                    for c in changes]},
            }},
        })
        require(not value.get("errors"), "GRAPHQL_ERROR")
        try:
            result = value["data"]["createCommitOnBranch"]["commit"]["oid"]
        except (KeyError, TypeError):
            raise CollectorError("INVALID_MUTATION_RESPONSE") from None
        require(oid(result) and result != base, "INVALID_MUTATION_OID")
        return result

    def commit(self, sha):
        require(oid(sha), "INVALID_COMMIT_OID")
        return self._json("GET", f"{REPO_API}/commits/{sha}")

    def blob(self, sha):
        require(oid(sha), "INVALID_BLOB_OID")
        return self._json("GET", f"{REPO_API}/git/blobs/{sha}")

    def tree(self, sha):
        require(oid(sha), "INVALID_TREE_OID")
        return self._json("GET", f"{REPO_API}/git/trees/{sha}?recursive=1")


class GitCheckout:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)

    def git(self, *args):
        try:
            return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            raise CollectorError("LOCAL_GIT_FAILED") from None

    def head(self):
        value = self.git("rev-parse", "--verify", "HEAD").decode("ascii").strip()
        require(oid(value), "INVALID_LOCAL_HEAD")
        require(Path(os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve()
                == self.root, "INVALID_CHECKOUT_ROOT")
        return value

    def staged(self):
        return set(os.fsdecode(x) for x in self.git("diff", "--cached", "--name-only", "-z").split(b"\0") if x)

    def before(self, base, path):
        raw = self.git("ls-tree", "-z", base, "--", path)
        if not raw:
            return None
        entries = raw.rstrip(b"\0").split(b"\0")
        require(len(entries) == 1, "INVALID_TREE_ENTRY")
        try:
            metadata, name = entries[0].split(b"\t", 1)
            mode, kind, sha = metadata.decode("ascii").split()
        except (ValueError, UnicodeError):
            raise CollectorError("INVALID_TREE_ENTRY") from None
        require(os.fsdecode(name) == path and mode == "100644" and kind == "blob" and oid(sha),
                "UNSUPPORTED_TREE_ENTRY")
        # Compare actual raw Git bytes, not a filtered checkout representation.
        payload = self.git("cat-file", "blob", sha)
        require(blob_oid(payload) == sha, "LOCAL_BLOB_MISMATCH")
        return payload

    def after(self, path):
        candidate = self.root / path
        for item in (candidate, *candidate.parents):
            if item == self.root:
                break
            require(not item.is_symlink(), "SYMLINK_OUTPUT")
        if not candidate.exists():
            return None
        require(candidate.is_file() and candidate.resolve().is_relative_to(self.root), "INVALID_OUTPUT_FILE")
        require((candidate.stat().st_mode & 0o111) == 0, "UNSUPPORTED_OUTPUT_MODE")
        with candidate.open("rb") as stream:
            payload = stream.read(MAX_FILE_BYTES + 1)
        require(len(payload) <= MAX_FILE_BYTES, "OUTPUT_TOO_LARGE")
        return payload


def collect_changes(checkout, base, collector):
    require(collector in ALLOWLIST, "UNKNOWN_COLLECTOR")
    require(checkout.staged() <= set(ALLOWLIST[collector]), "UNEXPECTED_STAGED_PATH")
    changes = []
    for path in ALLOWLIST[collector]:
        before, after = checkout.before(base, path), checkout.after(path)
        if after is None:
            # KLD intentionally preserves JSON-only Schumann updates when
            # chart generation skips. Never turn a missing tracked output
            # into an API deletion (the unchanged generator never deletes).
            require(before is None, "TRACKED_OUTPUT_MISSING")
            continue
        if before != after:
            changes.append(Change(path, after, "added" if before is None else "modified"))
    validate_changes(collector, changes)
    return changes


def validate_changes(collector, changes):
    require(collector in ALLOWLIST, "UNKNOWN_COLLECTOR")
    require(all(isinstance(c, Change) and c.path in ALLOWLIST[collector] and
                isinstance(c.payload, bytes) and c.status in ("added", "modified") and
                len(c.payload) <= MAX_FILE_BYTES for c in changes), "INVALID_CHANGE_SCOPE")
    require(len({c.path for c in changes}) == len(changes), "DUPLICATE_CHANGE_PATH")
    require(sum(len(c.payload) for c in changes) <= MAX_TOTAL_BYTES, "TOTAL_OUTPUT_TOO_LARGE")


def verify_commit(transport, base, sha, changes):
    obj = transport.commit(sha)
    require(isinstance(obj, dict) and obj.get("sha") == sha, "COMMIT_OID_MISMATCH")
    parents = obj.get("parents")
    require(isinstance(parents, list) and len(parents) == 1 and isinstance(parents[0], dict)
            and parents[0].get("sha") == base, "COMMIT_PARENT_MISMATCH")
    commit = obj.get("commit")
    verification = commit.get("verification") if isinstance(commit, dict) else None
    require(isinstance(verification, dict) and verification.get("verified") is True
            and verification.get("reason") == "valid", "COMMIT_NOT_VERIFIED")
    files = obj.get("files")
    expected = {c.path: c for c in changes}
    require(isinstance(files, list) and len(files) == len(expected) and
            all(isinstance(f, dict) and isinstance(f.get("filename"), str) for f in files) and
            {f["filename"] for f in files} == set(expected), "COMMIT_FILE_SCOPE_MISMATCH")
    require(all(file.get("status") == expected[file["filename"]].status and
                file.get("sha") == blob_oid(expected[file["filename"]].payload)
                for file in files), "COMMIT_FILE_METADATA_MISMATCH")
    tree_sha = commit.get("tree", {}).get("sha") if isinstance(commit.get("tree"), dict) else None
    require(oid(tree_sha), "INVALID_COMMIT_TREE")
    tree = transport.tree(tree_sha)
    require(tree.get("sha") == tree_sha and tree.get("truncated") is False
            and isinstance(tree.get("tree"), list), "INVALID_COMMIT_TREE_RESPONSE")
    relevant = [entry for entry in tree["tree"]
                if isinstance(entry, dict) and isinstance(entry.get("path"), str) and entry["path"] in expected]
    require(len(relevant) == len(expected) and {e["path"] for e in relevant} == set(expected)
            and all(e.get("mode") == "100644" and e.get("type") == "blob"
                    and e.get("sha") == blob_oid(expected[e["path"]].payload) for e in relevant),
            "COMMIT_TREE_FILE_MISMATCH")
    for file in files:
        change = expected[file["filename"]]
        expected_oid = blob_oid(change.payload)
        blob = transport.blob(expected_oid)
        require(isinstance(blob, dict) and blob.get("sha") == expected_oid and
                blob.get("encoding") == "base64" and blob.get("size") == len(change.payload)
                and isinstance(blob.get("content"), str), "BLOB_METADATA_MISMATCH")
        try:
            payload = base64.b64decode(blob["content"].replace("\n", "").replace("\r", ""), validate=True)
        except (ValueError, binascii.Error):
            raise CollectorError("INVALID_BLOB_ENCODING") from None
        require(payload == change.payload, "BLOB_CONTENT_MISMATCH")


def execute(collector, base, checkout, transport, now=None):
    require(oid(base) and checkout.head() == base, "CHECKOUT_HEAD_MISMATCH")
    changes = collect_changes(checkout, base, collector)
    require(transport.head() == base, "REMOTE_HEAD_MISMATCH")
    if not changes:
        return None
    validate_changes(collector, changes)
    if collector == "safecast":
        message = "safecast(Kaliningrad): update data/safecast_kaliningrad.json"
    else:
        stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%MZ")
        message = f"schumann: update (v2.4; fix-history; charts) {stamp}"
    # Exactly one mutation; errors from here onward are NOT retried.
    try:
        sha = transport.create(base, changes, message)
        require(oid(sha) and sha != base, "INVALID_MUTATION_OID")
        verify_commit(transport, base, sha, changes)
        require(transport.head() == sha, "POST_COMMIT_HEAD_MISMATCH")
    except CollectorError as exc:
        raise CollectorError("MUTATION_UNCONFIRMED_OR_REJECTED:" + str(exc)) from None
    except Exception:
        raise CollectorError("MUTATION_UNCONFIRMED_OR_REJECTED:UNEXPECTED_FAILURE") from None
    return sha


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collector", choices=sorted(ALLOWLIST))
    args = parser.parse_args(argv)
    try:
        require(os.environ.get("GITHUB_REPOSITORY") == REPOSITORY and
                os.environ.get("GITHUB_REF") == f"refs/heads/{BRANCH}", "UNAUTHORIZED_REPOSITORY_OR_REF")
        expected_workflow = f"{REPOSITORY}/.github/workflows/{WORKFLOW[args.collector]}@refs/heads/{BRANCH}"
        require(os.environ.get("GITHUB_EVENT_NAME") in {"schedule", "workflow_dispatch"} and
                os.environ.get("GITHUB_WORKFLOW_REF") == expected_workflow, "UNAUTHORIZED_WORKFLOW")
        base = os.environ.get("GITHUB_SHA", "")
        require(oid(base), "INVALID_EVENT_SHA")
        workspace = os.environ.get("GITHUB_WORKSPACE", "")
        output = os.environ.get("GITHUB_OUTPUT", "")
        require(bool(workspace) and bool(output), "MISSING_ACTIONS_CONTEXT")
        # Open the Actions output before mutation, but emit only after verification.
        with open(output, "a", encoding="utf-8") as stream:
            sha = execute(args.collector, base, GitCheckout(workspace),
                          GitHubTransport(os.environ.get("GITHUB_TOKEN", "")))
            changed = sha is not None
            stream.write("changed=true\n" if changed else "changed=false\n")
            stream.flush()
        if changed:
            print(f"Signed collector commit verified: {sha}")
        elif args.collector == "safecast":
            print("No changes in data/safecast_kaliningrad.json")
        else:
            print("No changes to commit")
        return 0
    except CollectorError as exc:
        print(f"Signed collector STOP: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # Never log exception objects, request/response payloads, or tokens.
        print("Signed collector STOP: UNEXPECTED_FAILURE", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
