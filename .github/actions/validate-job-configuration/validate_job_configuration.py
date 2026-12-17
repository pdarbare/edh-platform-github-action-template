"""
validate_job_configuration.py
------------------------------
Validates that every Databricks job defined in resources/**/*.yml
is correctly registered in both tags.yml and notification.yml.

Checks performed
----------------
PART 1 - tags.yml
    Every job under targets.prd.resources.jobs must have:
      - JobOwner tag
      - CriticalStatus tag

PART 2 - notification.yml
    Every job under targets.prd.resources.jobs must have:
      - webhook_notifications configured

PART 3 - resource files
    Every job key found under resources.jobs in any resource yml file
    (excluding tags.yml, notification.yml, and DDL/DML/DQL/DCL/History/onetime jobs)
    must exist in both tags.yml and notification.yml.

Exit codes
----------
0 - all checks passed
1 - one or more checks failed
"""

import os
import re
import sys
import glob
import argparse


# ---------------------------------------------------------------------------
# YAML helpers -- plain-text indent-aware parser (no PyYAML dependency)
# Handles CRLF line endings and trailing spaces on keys (e.g. "jobs: ")
# ---------------------------------------------------------------------------

def _lines(path):
    """Read file, strip CRLF, return list of lines."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        return [line.rstrip("\r\n") for line in fh]


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _content(line):
    """Strip leading/trailing whitespace."""
    return line.strip()


def _is_comment_or_blank(line):
    c = _content(line)
    return c == "" or c.startswith("#")


# ---------------------------------------------------------------------------
# PART 1 -- parse tags.yml
# Navigate: targets -> prd -> resources -> jobs -> <job_name> -> tags
# ---------------------------------------------------------------------------

def parse_tags_yml(tags_path):
    """
    Returns:
        jobs_tags : { job_name: { 'has_owner': bool, 'has_critical': bool } }
        errors    : list of parse-level error strings
    """
    errors = []
    jobs_tags = {}

    if not os.path.isfile(tags_path):
        errors.append("tags.yml not found at: {}".format(tags_path))
        return jobs_tags, errors

    lines = _lines(tags_path)

    STATE_ROOT      = "root"
    STATE_TARGETS   = "targets"
    STATE_PRD       = "prd"
    STATE_RESOURCES = "resources"
    STATE_JOBS      = "jobs"
    STATE_JOB       = "job"
    STATE_TAGS      = "tags"

    state            = STATE_ROOT
    indent_targets   = -1
    indent_prd       = -1
    indent_resources = -1
    indent_jobs      = -1
    indent_job       = -1
    indent_tags_sec  = -1
    indent_tag_key   = -1
    current_job      = None

    for raw in lines:
        if _is_comment_or_blank(raw):
            continue
        ind = _indent(raw)
        c   = _content(raw)

        if state == STATE_ROOT:
            if re.match(r'^targets\s*:\s*$', c):
                state = STATE_TARGETS
                indent_targets = ind
            continue

        if state == STATE_TARGETS:
            if ind <= indent_targets:
                state = STATE_ROOT
                continue
            if re.match(r'^prd\s*:\s*$', c):
                state = STATE_PRD
                indent_prd = ind
            continue

        if state == STATE_PRD:
            if ind <= indent_targets:
                state = STATE_ROOT
                continue
            if ind <= indent_prd:
                state = STATE_TARGETS
                continue
            if re.match(r'^resources\s*:\s*$', c):
                state = STATE_RESOURCES
                indent_resources = ind
            continue

        if state == STATE_RESOURCES:
            if ind <= indent_prd:
                state = STATE_PRD
                continue
            if re.match(r'^jobs\s*:\s*$', c):
                state = STATE_JOBS
                indent_jobs = ind
                indent_job  = -1
            continue

        if state == STATE_JOBS:
            if ind <= indent_resources:
                state = STATE_RESOURCES
                continue
            if indent_job == -1 and re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c):
                indent_job = ind
            if indent_job != -1 and ind == indent_job and re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c):
                current_job = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
                jobs_tags[current_job] = {"has_owner": False, "has_critical": False}
                indent_tags_sec = -1
                indent_tag_key  = -1
                state = STATE_JOB
                print("  [tags.yml] Found job: {}".format(current_job))
            continue

        if state == STATE_JOB:
            if ind <= indent_job:
                if re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c) and ind == indent_job:
                    current_job = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
                    jobs_tags[current_job] = {"has_owner": False, "has_critical": False}
                    indent_tags_sec = -1
                    indent_tag_key  = -1
                    print("  [tags.yml] Found job: {}".format(current_job))
                elif ind <= indent_resources:
                    state = STATE_RESOURCES
                continue
            if re.match(r'^tags\s*:\s*$', c):
                indent_tags_sec = ind
                state = STATE_TAGS
            continue

        if state == STATE_TAGS:
            if ind <= indent_job:
                if re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c) and ind == indent_job:
                    current_job = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
                    jobs_tags[current_job] = {"has_owner": False, "has_critical": False}
                    indent_tags_sec = -1
                    indent_tag_key  = -1
                    state = STATE_JOB
                    print("  [tags.yml] Found job: {}".format(current_job))
                elif ind <= indent_resources:
                    state = STATE_RESOURCES
                continue
            if indent_tag_key == -1:
                indent_tag_key = ind
            if ind == indent_tag_key and current_job:
                if c.startswith("JobOwner:"):
                    jobs_tags[current_job]["has_owner"] = True
                    print("  [tags.yml]   JobOwner found for {}".format(current_job))
                elif c.startswith("CriticalStatus:"):
                    jobs_tags[current_job]["has_critical"] = True
                    print("  [tags.yml]   CriticalStatus found for {}".format(current_job))
            continue

    return jobs_tags, errors


# ---------------------------------------------------------------------------
# PART 2 -- parse notification.yml
# Navigate: targets -> prd -> resources -> jobs -> <job_name> -> webhook_notifications
# ---------------------------------------------------------------------------

def parse_notification_yml(notif_path):
    """
    Returns:
        notif_jobs : { job_name: has_webhook (bool) }
        errors     : list of parse-level error strings
    """
    errors = []
    notif_jobs = {}

    if not os.path.isfile(notif_path):
        errors.append("notification.yml not found at: {}".format(notif_path))
        return notif_jobs, errors

    lines = _lines(notif_path)

    STATE_ROOT      = "root"
    STATE_TARGETS   = "targets"
    STATE_PRD       = "prd"
    STATE_RESOURCES = "resources"
    STATE_JOBS      = "jobs"
    STATE_JOB       = "job"

    state            = STATE_ROOT
    indent_targets   = -1
    indent_prd       = -1
    indent_resources = -1
    indent_jobs      = -1
    indent_job       = -1
    indent_job_body  = -1
    current_job      = None

    for raw in lines:
        if _is_comment_or_blank(raw):
            continue
        ind = _indent(raw)
        c   = _content(raw)

        if state == STATE_ROOT:
            if re.match(r'^targets\s*:\s*$', c):
                state = STATE_TARGETS
                indent_targets = ind
            continue

        if state == STATE_TARGETS:
            if ind <= indent_targets:
                state = STATE_ROOT
                continue
            if re.match(r'^prd\s*:\s*$', c):
                state = STATE_PRD
                indent_prd = ind
            continue

        if state == STATE_PRD:
            if ind <= indent_targets:
                state = STATE_ROOT
                continue
            if ind <= indent_prd:
                state = STATE_TARGETS
                continue
            if re.match(r'^resources\s*:\s*$', c):
                state = STATE_RESOURCES
                indent_resources = ind
            continue

        if state == STATE_RESOURCES:
            if ind <= indent_prd:
                state = STATE_PRD
                continue
            if re.match(r'^jobs\s*:\s*$', c):
                state = STATE_JOBS
                indent_jobs = ind
                indent_job  = -1
            continue

        if state == STATE_JOBS:
            if ind <= indent_resources:
                state = STATE_RESOURCES
                continue
            if indent_job == -1 and re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c):
                indent_job = ind
            if indent_job != -1 and ind == indent_job and re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c):
                current_job = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
                notif_jobs[current_job] = False
                indent_job_body = -1
                state = STATE_JOB
                print("  [notification.yml] Found job: {}".format(current_job))
            continue

        if state == STATE_JOB:
            if ind <= indent_job:
                if re.match(r'^[A-Za-z0-9_\-]+\s*:\s*$', c) and ind == indent_job:
                    current_job = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
                    notif_jobs[current_job] = False
                    indent_job_body = -1
                    print("  [notification.yml] Found job: {}".format(current_job))
                elif ind <= indent_resources:
                    state = STATE_RESOURCES
                continue
            if indent_job_body == -1:
                indent_job_body = ind
            if ind == indent_job_body and c.startswith("webhook_notifications:") and current_job:
                notif_jobs[current_job] = True
                print("  [notification.yml]   webhook_notifications found for {}".format(current_job))
            continue

    return notif_jobs, errors


# ---------------------------------------------------------------------------
# PART 3 -- parse resource files
# Find all job keys under resources -> jobs in every yml file
# ---------------------------------------------------------------------------

SKIP_PATTERN = re.compile(r'[-_](ddl|dml|dql|dcl|history|onetime)[-_]?', re.IGNORECASE)


def get_jobs_from_resource_file(filepath):
    """
    Extract all job names from resources.jobs section of a resource yml file.
    Handles:
      - CRLF line endings
      - Trailing spaces on 'jobs:' line  (e.g. 'jobs: ')
      - Files with both pipelines: and jobs: sections
      - Files with only jobs: or only pipelines:
    Returns list of job name strings.
    """
    lines = _lines(filepath)
    job_names = []

    found_jobs     = False
    jobs_indent    = -1
    job_key_indent = -1

    for raw in lines:
        if _is_comment_or_blank(raw):
            continue
        ind = _indent(raw)
        c   = _content(raw)

        # Detect 'jobs:' at any indent level (handles trailing spaces)
        if re.match(r'^jobs:\s*$', c):
            found_jobs     = True
            jobs_indent    = ind
            job_key_indent = -1
            continue

        if not found_jobs:
            continue

        # Stop when we step back to or above jobs: indent
        if ind <= jobs_indent:
            found_jobs = False
            continue

        # Auto-detect job key indent from first key under jobs:
        if job_key_indent == -1:
            job_key_indent = ind

        # Collect all keys at exactly job_key_indent
        if ind == job_key_indent and re.match(r'^[A-Za-z0-9_\-]+\s*:', c):
            job_name = re.match(r'^([A-Za-z0-9_\-]+)', c).group(1)
            job_names.append(job_name)

    return job_names


# ---------------------------------------------------------------------------
# Main validation logic
# ---------------------------------------------------------------------------

def validate(resources_dir, check_notifications=True):
    """
    Run all three validation parts.
    When check_notifications is False, notification.yml is not validated
    (only tags.yml is checked).
    Returns True if all checks pass, False if any fail.
    """
    tags_path  = os.path.join(resources_dir, "tags.yml")
    notif_path = os.path.join(resources_dir, "notification.yml")

    # -----------------------------------------------------------------------
    # Early exit: no resource job files at all
    # -----------------------------------------------------------------------
    all_yml = sorted([
        f for f in glob.glob(os.path.join(resources_dir, "**", "*.yml"), recursive=True)
        if os.path.basename(f) not in ("tags.yml", "notification.yml")
    ])

    if not all_yml:
        print("No resource job files found under resources/ -- skipping all checks.")
        return True

    print("Resource job files found -- proceeding with validation.")
    print()

    # -----------------------------------------------------------------------
    # PART 1 -- tags.yml
    # -----------------------------------------------------------------------
    print("=" * 60)
    print("PART 1 -- Validating job tags (tags.yml)")
    print("=" * 60)
    jobs_tags, tag_errors = parse_tags_yml(tags_path)
    for e in tag_errors:
        print("ERROR: {}".format(e))

    missing_tags_list = []
    for job, info in jobs_tags.items():
        missing = []
        if not info["has_owner"]:
            missing.append("JobOwner")
        if not info["has_critical"]:
            missing.append("CriticalStatus")
        if missing:
            entry = "  - {} (missing: {})".format(job, ", ".join(missing))
            missing_tags_list.append(entry)
            print("  MISSING TAGS: {}".format(entry.strip()))

    print("\nJobs found in tags.yml: {}".format(len(jobs_tags)))
    print()

    # -----------------------------------------------------------------------
    # PART 2 -- notification.yml
    # -----------------------------------------------------------------------
    print("=" * 60)
    print("PART 2 -- Validating job notifications (notification.yml)")
    print("=" * 60)
    notif_jobs, notif_errors = {}, []
    if check_notifications:
        notif_jobs, notif_errors = parse_notification_yml(notif_path)
        for e in notif_errors:
            print("ERROR: {}".format(e))
        print("\nJobs found in notification.yml: {}".format(len(notif_jobs)))
    else:
        print("SKIPPED -- notification.yml check is not enabled for this repository.")
    print()

    # -----------------------------------------------------------------------
    # PART 3 -- cross-check resource files
    # -----------------------------------------------------------------------
    print("=" * 60)
    print("PART 3 -- Cross-checking resource files")
    print("=" * 60)

    missing_from_tags  = []
    missing_from_notif = []
    missing_webhooks   = []

    for filepath in all_yml:
        basename  = os.path.basename(filepath)
        job_names = get_jobs_from_resource_file(filepath)

        if not job_names:
            print("  WARNING: Could not find job name in {}".format(basename))
            continue

        print("  Found {} job(s) in {}: {}".format(len(job_names), basename, ", ".join(job_names)))

        for job_name in job_names:

            # Skip DDL/DML/DQL/DCL/History/onetime jobs
            if SKIP_PATTERN.search(job_name):
                print("    Skipping DDL/DML/DQL/DCL/History/onetime job: {}".format(job_name))
                continue

            print("    Checking job: {}".format(job_name))

            # Check tags.yml
            if job_name not in jobs_tags:
                missing_from_tags.append("  - {} (from {})".format(job_name, basename))
                print("      MISSING from tags.yml")

            # Check notification.yml
            if check_notifications:
                print("    Checking notifications for job: {}".format(job_name))
                if job_name not in notif_jobs:
                    missing_from_notif.append("  - {} (from {})".format(job_name, basename))
                    print("      MISSING from notification.yml")
                elif not notif_jobs[job_name]:
                    missing_webhooks.append("  - {} (from {})".format(job_name, basename))
                    print("      MISSING webhook_notifications in notification.yml")

    print()

    # -----------------------------------------------------------------------
    # REPORT
    # -----------------------------------------------------------------------
    print("=" * 60)
    print("VALIDATION REPORT")
    print("=" * 60)

    has_errors = False
    error_lines = ["Job configuration validation failed:"]

    if missing_from_tags:
        has_errors = True
        error_lines.append("\n{} job(s) are missing from tags.yml:".format(len(missing_from_tags)))
        error_lines.extend(missing_from_tags)

    if missing_tags_list:
        has_errors = True
        error_lines.append(
            "\n{} job(s) in tags.yml are missing required tags (JobOwner and/or CriticalStatus):".format(
                len(missing_tags_list)
            )
        )
        error_lines.extend(missing_tags_list)

    if missing_from_notif:
        has_errors = True
        error_lines.append("\n{} job(s) are missing from notification.yml:".format(len(missing_from_notif)))
        error_lines.extend(missing_from_notif)

    if missing_webhooks:
        has_errors = True
        error_lines.append(
            "\n{} job(s) are missing webhook_notifications in notification.yml:".format(len(missing_webhooks))
        )
        error_lines.extend(missing_webhooks)

    if has_errors:
        print("\n".join(error_lines))
        print()
        print("Job Configuration Validation FAILED.")
        return False

    print("SUCCESS: All job configuration validations passed.")
    return True


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Validate Databricks job configuration against tags.yml and notification.yml"
    )
    parser.add_argument(
        "--resources-dir",
        default="resources",
        help="Path to the resources directory (default: resources)",
    )
    parser.add_argument(
        "--skip-notifications",
        action="store_true",
        help="Skip the notification.yml checks (validate tags.yml only)",
    )
    args = parser.parse_args()

    resources_dir = args.resources_dir
    if not os.path.isdir(resources_dir):
        print("ERROR: resources directory not found: {}".format(resources_dir))
        sys.exit(1)

    success = validate(resources_dir, check_notifications=not args.skip_notifications)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
