import unittest
from datetime import date, datetime, timedelta, timezone

from flask import g
from sqlalchemy import select

from app import create_app
from app.extensions import db, login_manager
from app.jobs.services import change_job_status, search_jobs
from app.models.communication import Notification
from app.models.identity import User
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import (
    OpenToWorkPreference,
    ProfessionalProfile,
)
from app.models.recruitment import Job
from app.profiles.services import update_open_to_work
from app.recommendations.career_services import (
    recommend_candidates_for_job,
    recommend_jobs_for_user,
)


class OpenToWorkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            "ENV": "development",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SECRET_KEY": "open-to-work-test-key",
            "TESTING": True,
            "SESSION_PROTECTION": None,
            "WTF_CSRF_ENABLED": False,
        })
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        db.session.remove()
        db.drop_all()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def make_user(self, name):
        user = User(
            email=f"{name.lower().replace(' ', '.')}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        db.session.flush()
        profile = ProfessionalProfile(
            user_id=user.id,
            headline=f"{name} professional",
            visibility="public",
        )
        db.session.add(profile)
        db.session.flush()
        return user, profile

    def make_organization(self, owner):
        organization = Organization(
            name=f"{owner.full_name} Organization",
            normalized_name=f"{owner.full_name.casefold()} organization",
            slug=f"{owner.id}-organization",
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=owner.id,
            role="recruiter",
            active=True,
        ))
        db.session.flush()
        return organization

    def make_job(self, organization, title="Data Analyst", *, status="published",
                 location="Accra", employment_type="full_time",
                 work_arrangement="remote"):
        job = Job(
            organization_id=organization.id,
            created_by_id=organization.memberships[0].user_id,
            title=title,
            description=f"{title} opportunity",
            employment_type=employment_type,
            work_arrangement=work_arrangement,
            location=location,
            status=status,
            published_at=datetime.now(timezone.utc) if status == "published" else None,
        )
        db.session.add(job)
        db.session.flush()
        return job

    def client_as(self, user):
        db.session.commit()
        g.pop("_login_user", None)
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = user.get_id()
            session["_fresh"] = True
        return client

    def preferences(self, **overrides):
        result = {
            "job_titles": ["Data Analyst", "Business Analyst"],
            "locations": ["Accra", "Kumasi"],
            "workplace_preferences": ["remote", "hybrid"],
            "employment_types": ["full_time", "contract"],
            "start_date": "immediately",
            "visibility": "private",
        }
        result.update(overrides)
        return result

    def test_api_saves_updates_and_removes_multiple_preferences(self):
        user, _ = self.make_user("Member")
        client = self.client_as(user)

        unauthenticated = self.app.test_client().get("/api/v1/profiles/me/open-to-work")
        self.assertEqual(401, unauthenticated.status_code)
        g.pop("_login_user", None)

        saved = client.put(
            "/api/v1/profiles/me/open-to-work",
            json=self.preferences(visibility="all_members"),
        )
        self.assertEqual(200, saved.status_code, saved.get_data(as_text=True))
        self.assertEqual(
            ["Data Analyst", "Business Analyst"],
            saved.get_json()["preferences"]["job_titles"],
        )
        self.assertEqual(
            ["Accra", "Kumasi"],
            saved.get_json()["preferences"]["locations"],
        )
        self.assertEqual(
            ["remote", "hybrid"],
            saved.get_json()["preferences"]["workplace_preferences"],
        )
        self.assertEqual(
            ["full_time", "contract"],
            saved.get_json()["preferences"]["employment_types"],
        )

        updated_payload = self.preferences(
            job_titles=["Product Manager", "product manager"],
            locations=["Tamale"],
            workplace_preferences=["on_site"],
            employment_types=["internship"],
            start_date="flexible",
            visibility="recruiters_only",
        )
        updated = client.put("/api/v1/profiles/me/open-to-work", json=updated_payload)
        self.assertEqual(200, updated.status_code)
        self.assertEqual(["Product Manager"], updated.get_json()["preferences"]["job_titles"])
        self.assertEqual("flexible", updated.get_json()["preferences"]["start_date"])
        self.assertEqual("recruiters_only", updated.get_json()["preferences"]["visibility"])

        removed = client.delete("/api/v1/profiles/me/open-to-work")
        self.assertEqual(200, removed.status_code)
        self.assertEqual("removed", removed.get_json()["status"])
        self.assertIsNone(
            client.get("/api/v1/profiles/me/open-to-work").get_json()["preferences"]
        )

    def test_invalid_values_do_not_create_or_overwrite_preferences(self):
        user, profile = self.make_user("Member")
        client = self.client_as(user)
        invalid = self.preferences(
            job_titles=["Data Analyst"],
            workplace_preferences=["anywhere"],
        )

        response = client.put("/api/v1/profiles/me/open-to-work", json=invalid)

        self.assertEqual(400, response.status_code)
        self.assertIsNone(db.session.scalar(
            select(OpenToWorkPreference).where(
                OpenToWorkPreference.profile_id == profile.id
            )
        ))

    def test_csrf_is_required_for_preference_updates(self):
        user, _ = self.make_user("CSRF Member")
        client = self.client_as(user)
        self.app.config["WTF_CSRF_ENABLED"] = True
        try:
            token = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
            payload = self.preferences()
            denied = client.put("/api/v1/profiles/me/open-to-work", json=payload)
            allowed = client.put(
                "/api/v1/profiles/me/open-to-work",
                json=payload,
                headers={"X-CSRFToken": token},
            )
            self.assertEqual(400, denied.status_code)
            self.assertEqual(200, allowed.status_code, allowed.get_data(as_text=True))
        finally:
            self.app.config["WTF_CSRF_ENABLED"] = False

    def test_visibility_is_applied_to_profile_and_recruiter_discovery(self):
        owner, owner_profile = self.make_user("Candidate")
        member, _ = self.make_user("Ordinary Member")
        recruiter, _ = self.make_user("Recruiter")
        organization = self.make_organization(recruiter)
        job = self.make_job(organization)

        update_open_to_work(owner, self.preferences(visibility="all_members"))
        member_profile = self.app.test_client().get(
            f"/api/v1/profiles/{owner.id}",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(200, member_profile.status_code)
        self.assertIsNone(member_profile.get_json()["profile"]["open_to_work"])
        member_response = self.client_as(member).get(f"/api/v1/profiles/{owner.id}")
        self.assertEqual(
            "all_members",
            member_response.get_json()["profile"]["open_to_work"]["visibility"],
        )

        update_open_to_work(owner, self.preferences(visibility="recruiters_only"))
        ordinary_response = self.client_as(member).get(f"/api/v1/profiles/{owner.id}")
        recruiter_response = self.client_as(recruiter).get(f"/api/v1/profiles/{owner.id}")
        self.assertIsNone(ordinary_response.get_json()["profile"]["open_to_work"])
        self.assertEqual(
            "recruiters_only",
            recruiter_response.get_json()["profile"]["open_to_work"]["visibility"],
        )

        update_open_to_work(owner, self.preferences(visibility="private"))
        private_profile = self.client_as(recruiter).get(f"/api/v1/profiles/{owner.id}")
        self.assertIsNone(private_profile.get_json()["profile"]["open_to_work"])
        candidates = recommend_candidates_for_job(recruiter, job.id)
        candidate = next(item for item in candidates.items if item["id"] == owner.id)
        self.assertNotIn("open_to_work", candidate)

        update_open_to_work(owner, self.preferences(visibility="recruiters_only"))
        candidates = recommend_candidates_for_job(recruiter, job.id)
        candidate = next(item for item in candidates.items if item["id"] == owner.id)
        self.assertEqual("recruiters_only", candidate["open_to_work"]["visibility"])

    def test_preferences_personalize_job_recommendations_and_search(self):
        member, _ = self.make_user("Job Seeker")
        organization = self.make_organization(member)
        match = self.make_job(organization, title="Data Analyst")
        other = self.make_job(
            organization,
            title="Backend Engineer",
            location="Kumasi",
            employment_type="contract",
            work_arrangement="on_site",
        )
        update_open_to_work(member, self.preferences(
            job_titles=["Data Analyst"],
            locations=["Accra"],
            workplace_preferences=["remote"],
            employment_types=["full_time"],
        ))

        recommendations = recommend_jobs_for_user(member)
        self.assertEqual(match.id, recommendations.items[0]["id"])
        self.assertIn("Open to Work", recommendations.items[0]["explanation"])
        search_results = search_jobs({}, user=member)
        self.assertEqual(match.id, search_results.items[0].id)
        self.assertNotEqual(match.id, other.id)

    def test_suggestions_use_current_public_jobs_and_live_locations(self):
        member, _ = self.make_user("Member")
        organization = self.make_organization(member)
        self.make_job(organization, title="Data Analyst")
        expired = self.make_job(organization, title="Data Analyst - Expired")
        expired.application_deadline = date.today() - timedelta(days=1)
        draft = self.make_job(organization, title="Data Analyst - Draft", status="draft")
        client = self.client_as(member)

        titles = client.get(
            "/api/v1/profiles/open-to-work/options?field=job_titles&q=Data"
        ).get_json()["options"]

        self.assertIn("Data Analyst", titles)
        self.assertNotIn(expired.title, titles)
        self.assertNotIn(draft.title, titles)

    def test_hiring_uses_existing_organization_membership_permissions(self):
        recruiter, _ = self.make_user("Recruiter")
        ordinary_member, _ = self.make_user("Ordinary Member")
        organization = self.make_organization(recruiter)
        path = f"/organizations/{organization.id}/jobs/new"

        denied = self.client_as(ordinary_member).get(path)
        allowed = self.client_as(recruiter).get(path)

        self.assertEqual(403, denied.status_code)
        self.assertEqual(200, allowed.status_code)

    def test_job_publication_notifies_only_matching_open_to_work_members(self):
        recruiter, _ = self.make_user("Hiring Recruiter")
        matching, _ = self.make_user("Matching Member")
        not_matching, _ = self.make_user("Other Member")
        organization = self.make_organization(recruiter)
        job = self.make_job(
            organization,
            title="Senior Data Analyst",
            status="draft",
            location="Accra, Ghana",
            employment_type="full_time",
            work_arrangement="remote",
        )
        update_open_to_work(matching, self.preferences(
            job_titles=["Data Analyst"],
            locations=["Accra"],
            workplace_preferences=["remote"],
            employment_types=["full_time"],
        ))
        update_open_to_work(not_matching, self.preferences(
            job_titles=["Teacher"],
            locations=["Kumasi"],
            workplace_preferences=["on_site"],
            employment_types=["internship"],
        ))

        change_job_status(recruiter, job.id, "published")

        event = db.session.scalar(
            select(Notification).where(
                Notification.recipient_id == matching.id,
                Notification.target_id == job.id,
            )
        )
        self.assertIsNotNone(event)
        self.assertEqual("recruitment", event.category)
        self.assertIsNone(db.session.scalar(
            select(Notification).where(
                Notification.recipient_id == not_matching.id,
                Notification.target_id == job.id,
            )
        ))

    def test_hiring_indicator_requires_an_active_authorized_published_job(self):
        from app.profiles.routes import _actively_hiring

        recruiter, _ = self.make_user("Active Recruiter")
        organization = self.make_organization(recruiter)
        self.assertFalse(_actively_hiring(recruiter.id))
        self.make_job(organization, status="draft")
        self.assertFalse(_actively_hiring(recruiter.id))
        self.make_job(organization, title="Published role")
        self.assertTrue(_actively_hiring(recruiter.id))
        recruiter.suspended_at = datetime.now(timezone.utc)
        db.session.flush()
        self.assertFalse(_actively_hiring(recruiter.id))


if __name__ == "__main__":
    unittest.main()
