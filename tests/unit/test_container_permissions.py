# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
from pathlib import Path


def test_service_user_cannot_replace_root_executed_application_scripts():
    dockerfile = (Path(__file__).parents[2] / "Dockerfile").read_text()
    assert "chown -R citizens:citizens /app" not in dockerfile
    assert "chmod -R a-w /app" in dockerfile
    assert 'ENTRYPOINT ["./start.sh"]' in dockerfile
    assert "CMD ./healthcheck.sh" in dockerfile
