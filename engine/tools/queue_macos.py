#!/usr/bin/env python3
"""Which queued build a Mac tests, decided when the Mac comes (rust-v2-macos.yml).

GitHub's Macs take most of an hour to come, and a build in the merge queue often doesn't live that long: anything that
changes ahead of it starts it again, at the back of the line for a Mac. On 30 December 2026, of 215 jobs that asked for one
in ten hours, 18 passed (#5604). So a build asks for a Mac, and the Mac tests whichever build would land the most by then.

  queue_macos.py take                    the commit this Mac should test, or nothing
  queue_macos.py say --commit <c> --check <id> --log <file> --passed yes|no    what came of it
  queue_macos.py settle --commit <c>     says `rust-v2` passed once both halves of it have

What it goes by is on GitHub, and it asks each time: nothing is reserved. Two Macs that take the same build waste one of them.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

MAC, OTHERS, WHOLE = "rust-v2 on macOS", "rust-v2 on Linux and Windows", "rust-v2"
# At most this many pull requests land at once: `max_entries_to_merge` in the queue's settings.
LANDS = 5
# What the Mac tests are made of. Two builds with the same of these have passed together.
TESTED = ("engine", ".github/workflows/rust-v2.yml", ".github/workflows/rust-v2-macos.yml")


def choose(builds):
    """The place of the build to test, or None. builds, front first: `same` (as the one ahead, for the Mac), `passed`, `failed`
    (how often), `going` (a Mac has it) and `out` (it can't land, whatever a Mac says).

    A pass counts for everything ahead of it, because they land together. After a failure it looks for the change that did it,
    halfway between the last pass and the failure, and tries a failure twice before it blames anybody."""
    good = max((i for i, b in enumerate(builds) if b["passed"]), default=-1)
    after = [i for i in range(good + 1, len(builds)) if not builds[i]["same"]]
    if not after:
        return None
    bad = next((i for i in after if builds[i]["failed"]), None)
    if bad is not None:
        between = [i for i in after if i < bad]
        for i in ([between[(len(between) - 1) // 2], *between] if between else [bad] if builds[bad]["failed"] < 2 else []):
            if not builds[i]["going"]:
                return i
        return None
    # The last build in reach that brings a change of its own. Where a Mac has one already, the next five after it.
    from_here = good
    while from_here < len(builds) - 1:
        reach = [i for i in after if from_here < i <= from_here + LANDS]
        if going := [i for i in reach if builds[i]["going"]]:
            from_here = going[-1]
        elif can := [i for i in reach if not builds[i]["out"]]:
            return can[-1]
        else:
            from_here += LANDS
    return None


def blamed(builds):
    """The place of a build whose own change fails: it failed twice, and everything ahead of it passed."""
    good = max((i for i, b in enumerate(builds) if b["passed"]), default=-1)
    after = [i for i in range(good + 1, len(builds)) if not builds[i]["same"]]
    return after[0] if after and builds[after[0]]["failed"] >= 2 else None


def run(*command, **more):
    return subprocess.run(command, check=True, capture_output=True, text=True, **more).stdout.strip()


def api(path, *more):
    for pause in (5, 15, 30, None):
        try:
            return json.loads(run("gh", "api", path, *more) or "null")
        except (subprocess.CalledProcessError, ValueError) as error:
            if pause is None:
                raise
            print(f"{path[:80]}: {getattr(error, 'stderr', '') or error}; asking again in {pause} s", file=sys.stderr)
            time.sleep(pause)


REPO = lambda: f"repos/{os.environ['GITHUB_REPOSITORY']}"
QUEUE = """query($owner:String!,$name:String!){repository(owner:$owner,name:$name){defaultBranchRef:ref(qualifiedName:"refs/heads/pilot-2"){target{oid}}
 mergeQueue(branch:"pilot-2"){entries(first:20){nodes{position headCommit{oid} pullRequest{number}}}}}}"""


def queue():
    """(main's commit, [(pull request, the commit of its build)], front first)."""
    owner, name = os.environ["GITHUB_REPOSITORY"].split("/")
    found = api("graphql", "-f", f"query={QUEUE}", "-f", f"owner={owner}", "-f", f"name={name}")["data"]["repository"]
    entries = sorted((found["mergeQueue"] or {"entries": {"nodes": []}})["entries"]["nodes"], key=lambda e: e["position"])
    return found["defaultBranchRef"]["target"]["oid"], [(e["pullRequest"]["number"], e["headCommit"]["oid"]) for e in entries if e["headCommit"]]


def checks(commit, name):
    """Every check of that name on this commit, oldest first."""
    return sorted(api(f"{REPO()}/commits/{commit}/check-runs?check_name={name.replace(' ', '%20')}&filter=all&per_page=100")["check_runs"], key=lambda c: c["id"])


def tested(commit):
    """What a Mac would test in this commit."""
    return tuple(run("git", "rev-parse", "--verify", "--quiet", f"{commit}:{path}") if subprocess.run(["git", "cat-file", "-e", f"{commit}:{path}"], capture_output=True).returncode == 0 else "" for path in TESTED)


def alive(check):
    """Whether the job that wrote this check is still on its Mac."""
    job = api(f"{REPO()}/actions/jobs/{check['external_id']}")
    return job["status"] != "completed"


def read():
    main, entries = queue()
    run("git", "fetch", "--quiet", "--no-tags", "--filter=blob:none", "origin", main, *(commit for _, commit in entries))
    ahead, builds = tested(main), []
    for number, commit in entries:
        mine, macs = tested(commit), checks(commit, MAC)
        builds.append({
            "number": number, "commit": commit, "same": mine == ahead,
            "passed": any(c["conclusion"] == "success" for c in macs),
            "failed": sum(c["conclusion"] == "neutral" for c in macs),
            "going": any(c["status"] != "completed" and alive(c) for c in macs),
            "out": any(c["conclusion"] not in (None, "success") for c in checks(commit, OTHERS)[-1:]),
        })
        ahead = mine
    return main, builds


def post(commit, name, status, conclusion=None, title="", summary="", job=None, check=None):
    """Writes a check on this commit, or changes the one given. Answers its id."""
    fields = [*(["-X", "PATCH"] if check else ["-f", f"head_sha={commit}"]), "-f", f"name={name}", "-f", f"status={status}", "-f", f"output[title]={title}", "-f", f"output[summary]={summary or title}"]
    if conclusion:
        fields += ["-f", f"conclusion={conclusion}"]
    if job:
        fields += ["-f", f"external_id={job}", "-f", f"details_url=https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}/job/{job}"]
    return api(f"{REPO()}/check-runs{f'/{check}' if check else ''}", *fields)["id"]


def this_job():
    jobs = api(f"{REPO()}/actions/runs/{os.environ['GITHUB_RUN_ID']}/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}/jobs?per_page=100")["jobs"]
    return next(j["id"] for j in jobs if j["runner_name"] == os.environ["RUNNER_NAME"] and j["status"] != "completed")


def settle(commit):
    """`rust-v2` passes when both halves have. Each half says its own first and then comes here, so whichever is last finds both."""
    others = next((c["conclusion"] for c in checks(commit, OTHERS)[-1:]), None)
    if others not in (None, "success"):
        post(commit, WHOLE, "completed", "failure", "Linux or Windows didn't pass")
        return False
    if not others or any(c["conclusion"] == "success" for c in checks(commit, WHOLE)):
        return False
    main, builds = read()
    mine = tested(commit)
    if mine == tested(main):
        why = "main has the same engine"
    elif found := next((b for b in builds if b["passed"] and tested(b["commit"]) == mine), None):
        why = f"a Mac passed the same engine in #{found['number']}'s build"
    else:
        return False
    post(commit, WHOLE, "completed", "success", f"Linux and Windows passed, and {why}")
    print(f"{commit[:9]}: {why}", file=sys.stderr)
    return True


def failed_tests(log):
    said = re.findall(r"^test (.+?) \.\.\. FAILED$", re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", log), re.M)
    return list(dict.fromkeys(said))[:20]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["take", "say", "settle"])
    parser.add_argument("--commit")
    parser.add_argument("--check")
    parser.add_argument("--log")
    parser.add_argument("--passed", choices=["yes", "no"])
    args = parser.parse_args()
    if args.what == "take":
        _, builds = read()
        for b in builds:
            print("#{number} {commit:.9} same={same} passed={passed} failed={failed} going={going} out={out}".format(**b), file=sys.stderr)
        place = choose(builds)
        commit = builds[place]["commit"] if place is not None else ""
        check = post(commit, MAC, "in_progress", title="On a Mac now", job=this_job()) if commit else ""
        print(f"commit={commit}\ncheck={check}")
    elif args.what == "say":
        what = failed_tests(open(args.log, errors="replace").read()) if args.passed == "no" and args.log and os.path.exists(args.log) else []
        said = "\n".join(f"- `{t}`" for t in what)
        # Neutral, because a failure can be another build's fault or chance. The one that's to blame is named below.
        post(args.commit, MAC, "completed", *(("success", "Passed") if args.passed == "yes" else ("neutral", "Failed, cause not known yet", said)), job=this_job(), check=args.check)
        _, builds = read()
        mine = tested(args.commit)
        for b in builds:
            if args.passed == "yes" and tested(b["commit"]) == mine:
                settle(b["commit"])
        if (place := blamed(builds)) is not None:
            b = builds[place]
            post(b["commit"], WHOLE, "completed", "failure", "The Mac tests fail with this change", "They passed without it, and failed twice with it.", job=this_job())
    else:
        settle(args.commit)


if __name__ == "__main__":
    main()
