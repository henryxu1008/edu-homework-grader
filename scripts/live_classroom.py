"""Run the live browser acceptance against real, isolated services on loopback."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web"
FIXTURES = ROOT / "infra/live-classroom"
API = "http://127.0.0.1:28001"
ISSUER = "http://localhost:28080/realms/edu-grader"
GRADER = "http://localhost:18010"
WEB_URL = "http://localhost:13000"
HTTP = build_opener(ProxyHandler({}))


def wait_for(url, process=None, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process and process.poll() is not None:
            raise RuntimeError(
                f"Server for {url} stopped with exit code {process.returncode}"
            )
        try:
            with HTTP.open(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (URLError, OSError):
            pass
        time.sleep(1)
    raise TimeoutError(f"Service did not become ready at {url}")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def verify_classroom():
    from sqlalchemy import select
    from edu_grader_api.audit import verify_audit_chain
    from edu_grader_api.db import SessionLocal
    from edu_grader_api.models import (
        AppealStatus,
        AuditChainHead,
        AuditLog,
        CorrectionAttempt,
        GradePublication,
        ReviewTaskStatus,
        ReviewAppeal,
        StudentAttempt,
        Tenant,
    )

    from edu_grader_api.services.assignment_results import (
        current_review_tasks,
        final_score,
    )

    with HTTP.open(GRADER + "/ready", timeout=5) as response:
        versions = json.load(response)["dependency_versions"]
    with SessionLocal() as session:
        tenant = session.scalars(select(Tenant).where(Tenant.slug == "pilot")).one()
        entries = session.scalars(
            select(AuditLog)
            .where(AuditLog.tenant_id == tenant.id)
            .order_by(AuditLog.sequence)
        ).all()
        head = session.get(AuditChainHead, tenant.id)
        if (
            not entries
            or not head
            or head.next_sequence != len(entries) + 1
            or head.latest_entry_hash != entries[-1].entry_hash
            or any(
                row.sequence != n or row.key_version == "legacy-unsigned"
                for n, row in enumerate(entries, start=1)
            )
            or not verify_audit_chain(session, tenant_id=tenant.id).valid
        ):
            raise RuntimeError("Classroom audit chain failed verification")
        events = Counter(entry.event_type for entry in entries)
        expected = {
            "question.published": 4,
            "assignment.published": 4,
            "student_attempt.submitted": 5,
            "grade.published": 5,
            "appeal.created": 1,
            "appeal.approved": 1,
        }
        if any(events[key] != count for key, count in expected.items()):
            raise RuntimeError("Missing or duplicated classroom audit events")
        published = set(
            session.scalars(
                select(GradePublication.attempt_id)
                .join(StudentAttempt, StudentAttempt.id == GradePublication.attempt_id)
                .where(StudentAttempt.tenant_id == tenant.id)
            )
        )
        if len(published) != 5 or any(
            published != {row.target_id for row in entries if row.event_type == event}
            for event in ("student_attempt.submitted", "grade.published")
        ):
            raise RuntimeError("Published attempts do not match the audit log")
        tasks = current_review_tasks(
            session, attempt_ids=list(published), include_feedback=True
        )
        if (
            len(tasks) != 5
            or {task.attempt_answer.attempt_id for task in tasks} != published
        ):
            raise RuntimeError("Expected one current review per published attempt")
        types = Counter(
            task.grading_run.question_version.question_type for task in tasks
        )
        if types != {"M1": 1, "M2": 1, "E1": 2, "E4": 1}:
            raise RuntimeError("Unexpected published grading runs")
        scores = {}
        for task in tasks:
            run = task.grading_run
            kind = run.question_version.question_type
            if kind == "E1":
                scores[task.attempt_answer.attempt_id] = final_score(task)
            if (
                task.status != ReviewTaskStatus.RESOLVED
                or run.grader_version == "grader-unavailable"
                or run.requires_review != (kind == "E4")
                or run.max_score != 1
                or (kind != "E1" and final_score(task) != 1)
            ):
                raise RuntimeError(f"Unexpected {kind} grading result")
            if kind == "E4" and (
                run.dependency_versions_json != versions
                or not any(
                    signal.get("kind") == "scoring_point"
                    and signal.get("code") == "cause"
                    for signal in run.evidence_json.get("signals", [])
                )
            ):
                raise RuntimeError(
                    "English review did not use the live Grader dependencies"
                )
        correction, appeal = session.execute(
            select(CorrectionAttempt, ReviewAppeal)
            .join(ReviewAppeal, ReviewAppeal.id == CorrectionAttempt.appeal_id)
            .where(CorrectionAttempt.original_attempt_id.in_(published))
        ).one()
        if (
            appeal.status != AppealStatus.APPROVED
            or any(
                row.target_id != appeal.id
                for row in entries
                if row.event_type.startswith("appeal.")
            )
            or appeal.original_attempt_id != correction.original_attempt_id
            or scores
            != {correction.original_attempt_id: 0, correction.correction_attempt_id: 1}
        ):
            raise RuntimeError(
                "Expected the approved E1 correction to advance from 0 to 1"
            )
        print(
            f"Verified 5 publications, E1 correction 0 -> 1, E4 dependencies, "
            f"{events.total()} signed audit events",
            flush=True,
        )


def check_local_stack():
    endpoint = os.getenv("DOCKER_HOST") if not os.getenv("DOCKER_CONTEXT") else None
    if not endpoint:
        endpoint = subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True,
        ).strip()
    target = urlsplit(endpoint)
    if target.scheme not in ("unix", "npipe") and not (
        target.scheme == "tcp" and target.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise RuntimeError("Live classroom needs a local Docker context")
    for port in (28001, 13000):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", port))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--serve", action="store_true", help="Leave running for manual acceptance"
    )
    parser.add_argument(
        "--external-grader",
        action="store_true",
        help="Use an existing real Grader on loopback port 18010",
    )
    options = parser.parse_args()
    check_local_stack()
    project = "edu-live-" + secrets.token_hex(5)
    compose = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        "compose.yaml",
        "-f",
        "infra/live-classroom/compose.yaml",
    ]
    realm = json.loads(
        (ROOT / "infra/keycloak/edu-grader-realm.json").read_text("utf-8")
    )
    subjects = {u["username"]: u["id"] for u in realm["users"]}
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            (
                "NUXT_",
                "KEYCLOAK_",
                "OIDC_",
                "GENERATOR_",
                "OPENAI_",
                "NITRO_",
                "BOOTSTRAP_",
                "GENERATION_",
                "POSTGRES_",
                "COMPOSE_",
                "GRADER_",
                "LANGUAGETOOL_",
                "ENGLISH_EMBEDDING_",
            )
        )
    }
    password = secrets.token_hex(24)
    env.update(
        COMPOSE_DISABLE_ENV_FILE="1",
        APP_ENV="development",
        NO_PROXY="localhost,127.0.0.1,::1",
        no_proxy="localhost,127.0.0.1,::1",
        OIDC_SCHOOL_ID_CLAIM="school_id",
        NUXT_OIDC_CLIENT_ID="edu-grader-web",
        AUDIT_HMAC_KEY_VERSION="local-acceptance",
        GENERATION_PROVIDER="fake",
        POSTGRES_PASSWORD=password,
        KEYCLOAK_ADMIN_BASE_URL=ISSUER.split("/realms/")[0],
        KEYCLOAK_STUDENT_PROVISIONER_CLIENT_ID="student-provisioner",
        KEYCLOAK_STUDENT_PROVISIONER_CLIENT_SECRET="",
        KEYCLOAK_ADMIN_USERNAME="local-admin",
        KEYCLOAK_ADMIN_PASSWORD=secrets.token_hex(24),
        KEYCLOAK_POSTGRES_PASSWORD=secrets.token_hex(24),
        DATABASE_URL=f"postgresql+psycopg://edu_grader:{password}@127.0.0.1:25432/edu_grader",
        REDIS_URL="redis://127.0.0.1:26379/0",
        OIDC_ISSUER=ISSUER,
        OIDC_TENANT_SLUG="pilot",
        OIDC_AUDIENCE="edu-grader-api",
        GRADER_BASE_URL=GRADER,
        OPENAI_API_KEY="",
        PROCESSOR_ALLOWED_HOSTS="localhost,grader,languagetool",
        AUDIT_HMAC_KEY=secrets.token_hex(32),
        EVALUATION_EVIDENCE_HMAC_KEY=secrets.token_hex(32),
        STUDENT_ACTIVATION_HMAC_KEY=secrets.token_hex(32),
        NUXT_APP_ENV="development",
        NUXT_OIDC_ISSUER=ISSUER,
        NUXT_CORE_API_BASE=API,
        NUXT_PUBLIC_API_BASE=API,
        NUXT_SESSION_PASSWORD=secrets.token_hex(36),
        NITRO_PORT="13000",
        NITRO_HOST="127.0.0.1",
        PYTHONUTF8="1",
    )
    run = dict(cwd=ROOT, env=env)
    python = [sys.executable, "-m"]
    with ExitStack() as stack:
        print(f"Starting {project}", flush=True)
        stack.callback(
            subprocess.run,
            [*compose, "down", "--volumes", "--rmi", "local"],
            **run,
            check=True,
        )
        services = ["postgres", "redis", "keycloak"]
        if not options.external_grader:
            services = ["--build", *services, "grader"]
        subprocess.run([*compose, "up", "-d", "--wait", *services], **run, check=True)
        subprocess.run(
            [*python, "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
            **run,
            check=True,
        )
        subprocess.run(
            [
                *python,
                "edu_grader_api.cli.provision_customer",
                "--tenant-slug",
                "pilot",
                "--tenant-name",
                "Local acceptance",
                "--operator-subject",
                subjects["pilot-admin"],
                "--teacher-subject",
                subjects["pilot-teacher"],
                "--teacher-name",
                "联调老师",
                "--teacher-email",
                "teacher@example.test",
                "--roster-csv",
                str(FIXTURES / "roster.csv"),
            ],
            **run,
            check=True,
        )
        wait_for(ISSUER + "/.well-known/openid-configuration", timeout=240)
        api = subprocess.Popen(
            [
                *python,
                "uvicorn",
                "edu_grader_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "28001",
                "--no-access-log",
            ],
            **run,
        )
        stack.callback(stop, api)
        wait_for(API + "/infrastructure-ready", api)
        web = subprocess.Popen(["node", ".output/server/index.mjs"], cwd=WEB, env=env)
        stack.callback(stop, web)
        wait_for(WEB_URL, web)
        wait_for(GRADER + "/ready")
        print("Live OIDC and classroom ready at " + WEB_URL, flush=True)
        if options.serve:
            while web.poll() is None and api.poll() is None:
                time.sleep(2)
            raise RuntimeError("The browser or API process exited unexpectedly")
        subprocess.run(
            [*python, "pytest", "-q", "apps/api/tests/test_live_grader_integration.py"],
            cwd=ROOT,
            env={
                **env,
                "LIVE_GRADER_INTEGRATION": "1",
                "LIVE_GRADER_DEPENDENCIES": "1",
            },
            check=True,
        )
        subprocess.run(
            [
                "node",
                "node_modules/@playwright/test/cli.js",
                "test",
                "--config=playwright.live.config.ts",
            ],
            cwd=WEB,
            env=env,
            check=True,
        )
        # Load the API for the first time with this stack's DSN and ephemeral signing key.
        os.environ.update(env)
        verify_classroom()


if __name__ == "__main__":
    main()
