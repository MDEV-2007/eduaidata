"""IlmIldizi side of the IlmIldizi -> EduIntelligence end-to-end check (synthetic only).

Run from the IlmIldizi backend directory, against a scratch database only:
    manage.py shell -c "exec(open(PATH).read())"   with E2E_ACTION set to:
  seed         - students, a test with 3 questions, completed attempts (names carry PIIMARKER)
  edit_key     - change the answer key of question 1 (new content version)
  answer_again - one more completed attempt after the edit
  counts       - print exportable counts as JSON
"""

import json
import os

from django.conf import settings
from django.utils import timezone
from tests.factories import make_question, make_subject, make_test_set, make_user
from tests_app.models import Attempt, AttemptAnswer, Question, TestSet
from tests_app.versioning import refresh_question_version

# Synthetic test data only: refuse anything but a local scratch database in synthetic mode.
_db = settings.DATABASES["default"]
if not settings.EDUEXPORT_IS_SYNTHETIC or not (
    _db["ENGINE"].endswith("sqlite3") or _db.get("HOST") in ("127.0.0.1", "localhost")
):
    raise SystemExit(
        "refusing: e2e fixtures only run on a local scratch database with "
        "EDUEXPORT_IS_SYNTHETIC=True"
    )

ACTION = os.environ["E2E_ACTION"]
MARK = "PIIMARKER"


def complete(attempt, questions, pattern):
    for q, ok in zip(questions, pattern, strict=True):
        choice = q.choices.get(is_correct=ok)
        AttemptAnswer.objects.create(
            attempt=attempt, question=q, selected_choice=choice, is_correct=ok, time_spent_sec=7
        )
    right = sum(pattern)
    now = timezone.now()
    Attempt.objects.filter(pk=attempt.pk).update(
        is_completed=True,
        completed_at=now,
        started_at=now - timezone.timedelta(minutes=9),
        correct_answers=right,
        wrong_answers=len(pattern) - right,
        skipped_answers=0,
        score=100.0 * right / len(pattern),
    )


if ACTION == "seed":
    subject = make_subject("Fizika", "fizika")
    questions = [make_question(subject, body=f"E2E savol {i}?") for i in range(3)]
    for q in questions:
        refresh_question_version(q)
    test = make_test_set(subject, questions, title="E2E test")
    for n in range(30):
        user, profile = make_user(f"{MARK}_student_{n}")
        user.first_name, user.last_name = f"{MARK}Ism{n}", f"{MARK}Fam{n}"
        user.email = f"{MARK}{n}@example.test"
        user.save()
        for k in range(1 + n % 2):
            attempt = Attempt.objects.create(profile=profile, test=test)
            complete(attempt, questions, [(n + k + i) % 3 != 0 for i in range(3)])
    print(json.dumps({"seeded": Attempt.objects.filter(is_completed=True).count()}))
elif ACTION == "edit_key":
    q = Question.objects.get(body="E2E savol 1?")
    for c in q.choices.all():
        c.is_correct = not c.is_correct
        c.save(update_fields=["is_correct"])
    refresh_question_version(q)
    print(json.dumps({"question": q.id, "version": Question.objects.get(pk=q.pk).content_version}))
elif ACTION == "answer_again":
    test = TestSet.objects.get(title="E2E test")
    questions = list(test.questions.order_by("id"))
    user, profile = make_user(f"{MARK}_late")
    attempt = Attempt.objects.create(profile=profile, test=test)
    complete(attempt, questions, [True, True, True])
    print(json.dumps({"attempt": attempt.id}))
elif ACTION == "counts":
    from eduexport.export import exportable_attempts

    print(
        json.dumps(
            {
                "attempts": exportable_attempts().count(),
                "answers": AttemptAnswer.objects.filter(attempt__in=exportable_attempts()).count(),
            }
        )
    )
