import unittest
from datetime import date, datetime, timedelta, timezone

from argon2 import PasswordHasher
from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.models.identity import User
from app.models.networking import UserBlock
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import (
    EmploymentHistory,
    EmploymentPreference,
    Industry,
    ProfessionalProfile,
    ProfileSkill,
    Skill,
)
from app.models.recruitment import Job, JobApplication, JobSkill, SavedJob
from app.recommendations.career_scoring import (
    CareerCandidateSignals,
    CareerJobSignals,
    DEFAULT_CAREER_WEIGHTS,
    normalize_career_weights,
    score_career_match,
)
from app.recommendations.career_services import (
    recommend_candidates_for_job,
    recommend_jobs_for_user,
)


class CareerMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            "ENV": "development",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SECRET_KEY": "test-key-not-for-production",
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

    def make_user(self, name, *, active=True, verified=True, suspended=False):
        user = User(
            email=f"{name.lower().replace(' ', '.')}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=active,
            email_verified_at=datetime.now(timezone.utc) if verified else None,
            suspended_at=datetime.now(timezone.utc) if suspended else None,
        )
        db.session.add(user)
        db.session.flush()
        profile = ProfessionalProfile(
            user_id=user.id,
            headline=f"{name} headline",
            about="Professional summary",
            visibility="public",
            show_skills=True,
            show_employment=True,
            show_location=True,
            show_education=True,
            show_certifications=True,
        )
        db.session.add(profile)
        db.session.flush()
        return user, profile

    def make_industry(self, name):
        industry = Industry(name=name, normalized_name=name.casefold())
        db.session.add(industry)
        db.session.flush()
        return industry

    def add_skill(self, profile, name):
        skill = db.session.scalar(
            db.select(Skill).where(Skill.normalized_name == name.casefold())
        )
        if skill is None:
            skill = Skill(name=name, normalized_name=name.casefold())
            db.session.add(skill)
            db.session.flush()
        db.session.add(ProfileSkill(
            profile_id=profile.id,
            skill_id=skill.id,
            proficiency="advanced",
            years_experience=4,
        ))
        db.session.flush()

    def add_preference(self, profile, value):
        db.session.add(EmploymentPreference(
            profile_id=profile.id,
            preference=value,
        ))
        db.session.flush()

    def add_employment(self, profile, title, years=4):
        today = date.today()
        db.session.add(EmploymentHistory(
            profile_id=profile.id,
            title=title,
            organization="Example Organization",
            start_date=today - timedelta(days=365 * years),
            currently_working=True,
        ))
        db.session.flush()

    def make_job(self, title="Python Developer", *, status="published",
                 deadline=None, skills=("Python",), industry=None,
                 employment_type="full_time", work_arrangement="remote",
                 min_experience=None, max_experience=None):
        organization = db.session.scalar(
            db.select(Organization).where(Organization.normalized_name == "example company")
        )
        if organization is None:
            organization = Organization(
                name="Example Company",
                normalized_name="example company",
                slug="example-company",
                visibility="public",
                organization_type="company",
            )
            db.session.add(organization)
            db.session.flush()
        job = Job(
            organization_id=organization.id,
            created_by_id=organization.memberships[0].user_id if organization.memberships else 1,
            title=title,
            description=f"{title} role",
            qualifications="Python and software engineering",
            min_experience_years=min_experience,
            max_experience_years=max_experience,
            employment_type=employment_type,
            work_arrangement=work_arrangement,
            industry_id=industry.id if industry else None,
            status=status,
            published_at=datetime.now(timezone.utc) if status == "published" else None,
            application_deadline=deadline,
        )
        db.session.add(job)
        db.session.flush()
        for name in skills:
            skill = db.session.scalar(
                db.select(Skill).where(Skill.normalized_name == name.casefold())
            )
            if skill is None:
                skill = Skill(name=name, normalized_name=name.casefold())
                db.session.add(skill)
                db.session.flush()
            db.session.add(JobSkill(job_id=job.id, skill_id=skill.id))
        db.session.flush()
        return job

    def make_recruiter(self, organization):
        recruiter, _ = self.make_user("Recruiter")
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=recruiter.id,
            role="recruiter",
            active=True,
        ))
        db.session.flush()
        return recruiter

    def test_weights_total_and_invalid_weights(self):
        self.assertEqual(100, sum(DEFAULT_CAREER_WEIGHTS.values()))
        with self.assertRaises(ValueError):
            normalize_career_weights({"unknown": 10})
        with self.assertRaises(ValueError):
            normalize_career_weights({"required_skills": -1})

    def job_signals(self, job):
        from app.recommendations.career_services import _job_signals
        return _job_signals(job)

    def candidate_signals(self, profile):
        from app.recommendations.career_services import _profile_signals
        return _profile_signals(profile)

    def test_strong_skill_match_outranks_partial_match(self):
        strong_user, strong_profile = self.make_user("Strong")
        weak_user, weak_profile = self.make_user("Weak")
        for name in ("Python", "SQL", "Flask"):
            self.add_skill(strong_profile, name)
        self.add_skill(weak_profile, "Python")
        job = self.make_job(skills=("Python", "SQL", "Flask"))

        strong = score_career_match(
            self.job_signals(job),
            self.candidate_signals(strong_profile),
        )
        weak = score_career_match(
            self.job_signals(job),
            self.candidate_signals(weak_profile),
        )

        self.assertGreater(strong.score, weak.score)
        self.assertIn("required skill", strong.explanation)

    def test_experience_range_and_industry_match(self):
        candidate, profile = self.make_user("Experienced")
        industry = self.make_industry("Technology")
        profile.industry_id = industry.id
        self.add_employment(profile, "Senior Python Developer", years=6)
        job = self.make_job(
            industry=industry,
            min_experience=3,
            max_experience=8,
        )

        result = score_career_match(
            self.job_signals(job),
            self.candidate_signals(profile),
        )

        self.assertIn("experience", result.explanation.lower())
        self.assertIn("industry", result.explanation.lower())

    def test_employment_preferences_and_location_match(self):
        candidate, profile = self.make_user("Preference Match")
        self.add_preference(profile, "full_time")
        self.add_preference(profile, "remote")
        job = self.make_job(
            employment_type="full_time",
            work_arrangement="remote",
        )

        result = score_career_match(
            self.job_signals(job),
            self.candidate_signals(profile),
        )

        self.assertIn("preferred", result.explanation.lower())

    def test_missing_candidate_information_does_not_get_negative_score(self):
        candidate, profile = self.make_user("Cold Start")
        job = self.make_job(skills=("Python",), min_experience=5)

        result = score_career_match(
            self.job_signals(job),
            self.candidate_signals(profile),
        )

        self.assertGreaterEqual(result.score, 0)
        self.assertLessEqual(result.score, 1)
        self.assertTrue(result.explanation)

    def test_closed_expired_and_unpublished_jobs_are_excluded(self):
        professional, profile = self.make_user("Applicant")
        self.make_job(status="published", deadline=date.today())
        self.make_job(status="closed", title="Closed")
        self.make_job(status="draft", title="Draft")
        self.make_job(
            status="published",
            title="Expired",
            deadline=date.today() - timedelta(days=1),
        )

        results = recommend_jobs_for_user(professional)

        titles = [item["title"] for item in results.items]
        self.assertIn("Python Developer", titles)
        self.assertNotIn("Closed", titles)
        self.assertNotIn("Draft", titles)
        self.assertNotIn("Expired", titles)

    def test_saved_and_applied_jobs_remain_visible_with_status_flags(self):
        professional, profile = self.make_user("Applicant")
        saved = self.make_job(title="Saved")
        applied = self.make_job(title="Applied")
        db.session.add(SavedJob(user_id=professional.id, job_id=saved.id))
        db.session.add(JobApplication(
            job_id=applied.id,
            applicant_id=professional.id,
            status="submitted",
        ))
        db.session.flush()

        results = recommend_jobs_for_user(professional)
        items = {item["title"]: item for item in results.items}

        self.assertTrue(items["Saved"]["saved"])
        self.assertEqual("submitted", items["Applied"]["applied_status"])

    def test_recommendations_report_only_visible_matched_skill_names(self):
        professional, profile = self.make_user("Skilled")
        self.add_skill(profile, "Python")
        job = self.make_job(skills=("Python", "SQL"))

        result = recommend_jobs_for_user(professional)
        item = next(candidate for candidate in result.items if candidate["id"] == job.id)

        self.assertEqual(["Python"], item["matched_skills"])
        profile.show_skills = False
        db.session.flush()
        hidden_result = recommend_jobs_for_user(professional)
        hidden_item = next(candidate for candidate in hidden_result.items if candidate["id"] == job.id)
        self.assertEqual([], hidden_item["matched_skills"])

    def test_private_blocked_inactive_suspended_profiles_are_excluded_for_candidates(self):
        recruiter, _ = self.make_user("Recruiter")
        organization = Organization(
            name="Test Org",
            normalized_name="test org",
            slug="test-org",
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=recruiter.id,
            role="recruiter",
            active=True,
        ))
        job = self.make_job(title="Recruitment Job")
        job.organization_id = organization.id
        db.session.flush()

        private, _ = self.make_user("Private")
        private_professional = private.professional_profile
        private_professional.visibility = "private"
        blocked, _ = self.make_user("Blocked")
        inactive, _ = self.make_user("Inactive", active=False)
        suspended, _ = self.make_user("Suspended", suspended=True)
        db.session.add(UserBlock(blocker_id=recruiter.id, blocked_id=blocked.id))
        db.session.flush()

        results = recommend_candidates_for_job(recruiter, job.id)
        ids = {item["id"] for item in results.items}

        self.assertNotIn(private.id, ids)
        self.assertNotIn(blocked.id, ids)
        self.assertNotIn(inactive.id, ids)
        self.assertNotIn(suspended.id, ids)

    def test_hidden_candidate_skills_and_experience_not_used_or_exposed(self):
        recruiter, _ = self.make_user("Recruiter")
        organization = Organization(
            name="Hidden Org",
            normalized_name="hidden org",
            slug="hidden-org",
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=recruiter.id,
            role="recruiter",
            active=True,
        ))
        job = self.make_job(title="Hidden Match")
        job.organization_id = organization.id
        candidate, profile = self.make_user("Hidden Candidate")
        profile.show_skills = False
        profile.show_employment = False
        profile.show_location = False
        self.add_skill(profile, "ConfidentialSkill")
        self.add_employment(profile, "Confidential Role")
        db.session.flush()

        results = recommend_candidates_for_job(recruiter, job.id)

        self.assertEqual(1, len(results.items))
        item = results.items[0]
        self.assertIsNone(item["location"])
        self.assertNotIn("ConfidentialSkill", item["explanation"])
        self.assertNotIn("Confidential Role", item["explanation"])

    def test_recruiter_authorization_is_enforced(self):
        unauthorized, _ = self.make_user("Unauthorized")
        recruiter, _ = self.make_user("Recruiter")
        organization = Organization(
            name="Auth Org",
            normalized_name="auth org",
            slug="auth-org",
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=recruiter.id,
            role="recruiter",
            active=True,
        ))
        job = self.make_job(title="Authorized Job")
        job.organization_id = organization.id
        db.session.flush()

        with self.assertRaises(ValueError) as unauthorized_error:
            recommend_candidates_for_job(unauthorized, job.id)
        with self.assertRaises(ValueError) as wrong_organization_error:
            other, _ = self.make_user("Other")
            recommend_candidates_for_job(other, job.id)

        self.assertIn("access", str(unauthorized_error.exception).lower())
        self.assertIn("access", str(wrong_organization_error.exception).lower())

    def test_deterministic_ranking_and_pagination(self):
        professional, profile = self.make_user("Viewer")
        weak = self.make_job(title="Weak")
        strong = self.make_job(title="Strong", skills=("Python", "SQL"))
        self.add_skill(profile, "Python")
        self.add_skill(profile, "SQL")

        first = recommend_jobs_for_user(professional, page=1, per_page=1)
        second = recommend_jobs_for_user(professional, page=1, per_page=1)
        next_page = recommend_jobs_for_user(professional, page=2, per_page=1)

        self.assertEqual(first.items, second.items)
        self.assertEqual(strong.id, first.items[0]["id"])
        self.assertNotEqual(first.items[0]["id"], next_page.items[0]["id"])

    def test_api_authentication_pagination_and_serialization(self):
        viewer, _ = self.make_user("API Viewer")
        self.make_job(title="API Job")
        client = self.app.test_client()

        unauthorized = client.get("/api/v1/recommendations/jobs")
        self.assertEqual(401, unauthorized.status_code)

        viewer.password_hash = PasswordHasher().hash("TestPassword123!")
        viewer.email = "career-api@example.test"
        db.session.commit()
        login = client.post("/api/v1/auth/login", json={
            "email": viewer.email,
            "password": "TestPassword123!",
            "remember": False,
        })
        self.assertEqual(200, login.status_code, login.get_data(as_text=True)[:300])
        response = client.get("/api/v1/recommendations/jobs?page=1&per_page=1")
        invalid = client.get("/api/v1/recommendations/jobs?page=0&per_page=51")

        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertIn("recommendations", body)
        self.assertIn("explanation", body["recommendations"][0])
        self.assertNotIn("score", body["recommendations"][0])
        self.assertEqual(400, invalid.status_code)

    def test_candidate_api_recruiter_authorization(self):
        unauthorized, _ = self.make_user("Unauthorized")
        recruiter, _ = self.make_user("Recruiter")
        organization = Organization(
            name="Candidate API Org",
            normalized_name="candidate api org",
            slug="candidate-api-org",
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=recruiter.id,
            role="recruiter",
            active=True,
        ))
        job = self.make_job(title="Candidate API Job")
        job.organization_id = organization.id
        db.session.flush()

        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = unauthorized.get_id()
            session["_fresh"] = True
        denied = client.get(f"/api/v1/recommendations/jobs/{job.id}/candidates")

        self.assertIn(denied.status_code, (403, 404))
        self.assertIn("error", denied.get_json())

    def test_query_count_grows_bounded_as_jobs_increase(self):
        professional, profile = self.make_user("Query User")
        self.add_skill(profile, "Python")
        for index in range(12):
            self.make_job(title=f"Job {index}", skills=("Python",))
        db.session.flush()
        count = 0

        def counter(*args, **kwargs):
            nonlocal count
            count += 1

        event.listen(db.engine, "before_cursor_execute", counter)
        try:
            recommend_jobs_for_user(professional)
        finally:
            event.remove(db.engine, "before_cursor_execute", counter)

        self.assertLessEqual(count, 30)


if __name__ == "__main__":
    unittest.main()
