import unittest
from datetime import date, datetime, timedelta, timezone

from app.extensions import db, login_manager
from app.feed.services import search_posts
from app.models.feed import Post
from app.models.identity import User
from app.models.networking import Connection, UserBlock
from app.models.organizations import Organization
from app.models.professional import (
    District,
    EmploymentHistory,
    GhanaRegion,
    Industry,
    Locality,
    ProfessionalProfile,
    ProfileSkill,
    Skill,
)
from app.models.recruitment import Job, JobSkill
from app.search.services import SearchError, search_all, search_people, search_skills
from tests.postgres_test_support import (
    create_test_app,
    drop_test_schema,
    reset_test_schema,
)


class GlobalSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_test_app(
            {
                "SECRET_KEY": "global-search-test-secret",
                "SESSION_PROTECTION": None,
                "WTF_CSRF_ENABLED": False,
            }
        )
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        reset_test_schema()

    def tearDown(self):
        drop_test_schema()
        self.context.pop()

    def make_user(
        self,
        name,
        *,
        visibility="public",
        show_skills=True,
        show_employment=True,
        show_location=True,
    ):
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
            headline=f"{name} software engineer",
            about="Builds reliable services",
            visibility=visibility,
            show_skills=show_skills,
            show_employment=show_employment,
            show_education=True,
            show_location=show_location,
        )
        db.session.add(profile)
        db.session.flush()
        return user, profile

    def make_skill(self, name):
        skill = db.session.scalar(
            db.select(Skill).where(Skill.normalized_name == name.casefold())
        )
        if skill is None:
            skill = Skill(name=name, normalized_name=name.casefold())
            db.session.add(skill)
            db.session.flush()
        return skill

    def add_profile_skill(self, profile, skill):
        db.session.add(
            ProfileSkill(
                profile_id=profile.id,
                skill_id=skill.id,
                proficiency="advanced",
                years_experience=4,
            )
        )
        db.session.flush()

    def make_organization(self, name, *, visibility="public", industry=None):
        organization = Organization(
            name=name,
            normalized_name=name.casefold(),
            slug=name.lower().replace(" ", "-"),
            description=f"{name} works in technology",
            website="https://example.test",
            contact_email="private-contact@example.test",
            contact_phone="0240000000",
            visibility=visibility,
            organization_type="company",
            industry_id=industry.id if industry else None,
        )
        db.session.add(organization)
        db.session.flush()
        return organization

    def make_job(
        self,
        employer,
        organization,
        title,
        *,
        skill=None,
        industry=None,
        status="published",
        deadline_offset=30,
    ):
        job = Job(
            organization_id=organization.id,
            created_by_id=employer.id,
            industry_id=industry.id if industry else None,
            title=title,
            description=f"Join us as a {title}",
            responsibilities="Build and maintain software",
            qualifications="Relevant experience",
            employment_type="full_time",
            work_arrangement="remote",
            location="Accra",
            status=status,
            published_at=datetime.now(timezone.utc),
            application_deadline=(
                date.today() + timedelta(days=deadline_offset)
                if deadline_offset is not None
                else None
            ),
            salary_visible=False,
            min_experience_years=2,
            max_experience_years=5,
        )
        db.session.add(job)
        db.session.flush()
        if skill is not None:
            db.session.add(JobSkill(job_id=job.id, skill_id=skill.id))
            db.session.flush()
        return job

    def test_global_search_matches_people_jobs_companies_posts_and_skills(self):
        person, profile = self.make_user("Alice Anane")
        skill = self.make_skill("Python")
        self.add_profile_skill(profile, skill)
        db.session.add(
            EmploymentHistory(
                profile_id=profile.id,
                title="Python Engineer",
                organization="Acme Analytics",
                start_date=date.today() - timedelta(days=365 * 4),
                currently_working=True,
            )
        )
        organization = self.make_organization("Acme Analytics")
        employer, _ = self.make_user("Hiring Manager")
        job = self.make_job(
            employer,
            organization,
            "Python Developer",
            skill=skill,
        )
        post = Post(
            author_id=person.id,
            content="Sharing a Python data platform update",
            audience="public",
            moderation_state="visible",
        )
        db.session.add(post)
        db.session.commit()

        results = search_all("pYtHoN", viewer=None, per_page=10)

        self.assertEqual([profile.id], [item.id for item in results["people"].items])
        self.assertEqual([job.id], [item.id for item in results["jobs"].items])
        self.assertEqual([post.id], [item["id"] for item in results["posts"].items])
        self.assertEqual("Python", results["skills"][0]["name"])
        self.assertEqual(1, results["skills"][0]["professional_count"])
        self.assertEqual(1, results["skills"][0]["job_count"])
        skill_filtered_jobs = search_all(
            "",
            category="jobs",
            filters={"skill": "python"},
            viewer=None,
        )["jobs"]
        self.assertEqual([job.id], [item.id for item in skill_filtered_jobs.items])
        empty_results = search_all("nomatch-search-term", viewer=None)
        self.assertEqual(0, empty_results["people"].total)
        self.assertEqual(0, empty_results["jobs"].total)
        self.assertEqual(0, empty_results["companies"].total)
        self.assertEqual(0, empty_results["posts"].total)
        headline_results = search_all(
            "software engineer",
            category="people",
            viewer=None,
        )["people"]
        self.assertIn(profile.id, [item.id for item in headline_results.items])

        companies = search_all(
            "acme",
            category="companies",
            viewer=None,
        )
        self.assertEqual([organization.id], [item.id for item in companies["companies"].items])
        organization_alias = search_all(
            "acme",
            category="organizations",
            viewer=None,
        )
        self.assertEqual(
            [organization.id],
            [item.id for item in organization_alias["companies"].items],
        )

    def test_filters_pagination_and_publication_visibility(self):
        employer, _ = self.make_user("Hiring Manager")
        industry = Industry(name="Technology", normalized_name="technology")
        db.session.add(industry)
        db.session.flush()
        public_org = self.make_organization("Public Works", industry=industry)
        private_org = self.make_organization(
            "Private Works",
            visibility="private",
            industry=industry,
        )
        first_job = self.make_job(
            employer,
            public_org,
            "Engineer One",
            industry=industry,
        )
        second_job = self.make_job(
            employer,
            public_org,
            "Engineer Two",
            industry=industry,
        )
        self.make_job(employer, private_org, "Hidden Engineer", industry=industry)
        self.make_job(
            employer,
            public_org,
            "Draft Engineer",
            industry=industry,
            status="draft",
        )
        self.make_job(
            employer,
            public_org,
            "Expired Engineer",
            industry=industry,
            deadline_offset=-1,
        )
        db.session.commit()

        jobs = search_all(
            "",
            category="jobs",
            filters={
                "employment_type": "full_time",
                "location": "Accra",
                "industry": "Tech",
            },
            viewer=None,
            page=1,
            per_page=1,
        )["jobs"]
        self.assertEqual(2, jobs.total)
        self.assertEqual(1, len(jobs.items))
        self.assertIn(jobs.items[0].id, {first_job.id, second_job.id})
        self.assertTrue(jobs.has_next)

        organization_results = search_all(
            "",
            category="companies",
            filters={"organization_type": "company", "industry": "Tech"},
            viewer=None,
        )["companies"]
        self.assertEqual(["Public Works"], [item.name for item in organization_results.items])

    def test_people_skill_experience_filters_and_visibility(self):
        viewer, _ = self.make_user("Viewer")
        visible_user, visible_profile = self.make_user("Visible Engineer")
        private_user, _ = self.make_user("Private Engineer", visibility="private")
        hidden_skill_user, hidden_skill_profile = self.make_user(
            "Hidden Skills",
            show_skills=False,
        )
        skill = self.make_skill("Kubernetes")
        self.add_profile_skill(visible_profile, skill)
        self.add_profile_skill(hidden_skill_profile, skill)
        db.session.add(
            EmploymentHistory(
                profile_id=visible_profile.id,
                title="Platform Engineer",
                organization="Public Works",
                start_date=date.today() - timedelta(days=365 * 4),
                currently_working=True,
            )
        )
        db.session.add(UserBlock(blocker_id=viewer.id, blocked_id=visible_user.id))
        db.session.commit()

        skill_results = search_people(
            {"skill": "kube"},
            viewer=viewer,
            rate_limit=False,
        )
        self.assertEqual([], skill_results.items)

        experience_results = search_people(
            {"experience": "mid"},
            viewer=None,
            rate_limit=False,
        )
        self.assertEqual([visible_user.id], [item.user_id for item in experience_results.items])
        self.assertNotIn(private_user.id, [item.user_id for item in experience_results.items])
        self.assertNotIn(hidden_skill_user.id, [item.user_id for item in skill_results.items])
        self.assertEqual(0, search_skills("kube", viewer=viewer)[0]["professional_count"])

    def test_people_search_ranks_full_and_name_part_matches_and_paginates(self):
        exact, exact_profile = self.make_user("Kwame Mensah")
        partial, _ = self.make_user("Kwame Mensah Addo")
        headline_match, headline_profile = self.make_user("Ama Owusu")
        exact_profile.headline = "Technology leader"
        headline_profile.headline = "Kwame Mensah specialist"
        db.session.commit()

        ranked = search_people(
            {"q": "  kwame   mensah  "},
            viewer=None,
            per_page=10,
            rate_limit=False,
        )
        self.assertEqual(
            [exact.id, partial.id, headline_match.id],
            [profile.user_id for profile in ranked.items],
        )

        first_name = search_people(
            {"q": "KWAME"},
            viewer=None,
            per_page=1,
            rate_limit=False,
        )
        second_page = search_people(
            {"q": "kwame"},
            viewer=None,
            page=2,
            per_page=1,
            rate_limit=False,
        )
        self.assertGreaterEqual(first_name.total, 2)
        self.assertTrue(first_name.has_next)
        self.assertNotEqual(first_name.items[0].user_id, second_page.items[0].user_id)

    def test_people_search_matches_visible_current_employer_skills_and_location(self):
        person, profile = self.make_user("Akosua Mensah")
        skill = self.make_skill("Python")
        self.add_profile_skill(profile, skill)
        industry = Industry(name="Software", normalized_name="software")
        region = GhanaRegion(code="GA", name="Greater Accra")
        db.session.add_all([industry, region])
        db.session.flush()
        district = District(
            region_id=region.id,
            name="Accra Metropolitan",
            normalized_name="accra metropolitan",
        )
        db.session.add(district)
        db.session.flush()
        locality = Locality(
            district_id=district.id,
            name="Accra",
            normalized_name="accra",
        )
        db.session.add(locality)
        db.session.flush()
        profile.industry_id = industry.id
        profile.region_id = region.id
        profile.district_id = district.id
        profile.locality_id = locality.id
        db.session.add(
            EmploymentHistory(
                profile_id=profile.id,
                title="Software Engineer",
                organization="Nkabom Labs",
                location="Accra",
                start_date=date.today() - timedelta(days=365),
                currently_working=True,
            )
        )
        db.session.commit()

        for term in ("software engineer", "python", "nkabom labs", "accra", "software"):
            with self.subTest(term=term):
                result = search_people(
                    {"q": term},
                    viewer=None,
                    rate_limit=False,
                )
                self.assertIn(person.id, [item.user_id for item in result.items])

        response = self.app.test_client().get(
            "/api/v1/search?q=nkabom%20labs&category=people"
        )
        self.assertEqual(200, response.status_code)
        card = response.get_json()["results"]["people"]["items"][0]
        self.assertEqual("Software Engineer", card["current_job_title"])
        self.assertEqual("Nkabom Labs", card["current_organization"])
        self.assertEqual("Builds reliable services", card["summary"])
        self.assertEqual("Accra", card["location"])
        self.assertTrue(card["profile_url"].startswith("/professionals/"))

    def test_people_search_cards_obey_profile_visibility_flags_and_account_status(self):
        visible, visible_profile = self.make_user(
            "Public Profile",
            show_skills=False,
            show_employment=False,
            show_location=False,
        )
        hidden_job = EmploymentHistory(
            profile_id=visible_profile.id,
            title="Secret Engineer",
            organization="Private Employer",
            currently_working=True,
        )
        inactive, _ = self.make_user("Inactive Profile")
        inactive.account_active = False
        suspended, _ = self.make_user("Suspended Profile")
        suspended.suspended_at = datetime.now(timezone.utc)
        db.session.add(hidden_job)
        db.session.commit()

        response = self.app.test_client().get(
            "/api/v1/search?q=Public%20Profile&category=people"
        )
        self.assertEqual(200, response.status_code)
        payload = response.get_json()
        self.assertEqual([visible.id], [
            item["id"] for item in payload["results"]["people"]["items"]
        ])
        card = payload["results"]["people"]["items"][0]
        self.assertIsNone(card["current_job_title"])
        self.assertIsNone(card["current_organization"])
        self.assertIsNone(card["location"])
        self.assertEqual([], card["skills"])
        self.assertEqual("Builds reliable services", card["summary"])
        self.assertNotIn("private", response.get_data(as_text=True).casefold())

        for excluded_name in ("Inactive Profile", "Suspended Profile", "Private Employer"):
            with self.subTest(excluded_name=excluded_name):
                result = search_people(
                    {"q": excluded_name},
                    viewer=None,
                    rate_limit=False,
                )
                self.assertNotIn(
                    excluded_name,
                    [profile.user.full_name for profile in result.items],
                )

    def test_post_search_obeys_connection_visibility_and_blocking(self):
        viewer, _ = self.make_user("Viewer")
        connected_author, _ = self.make_user("Connected Author")
        blocked_author, _ = self.make_user("Blocked Author")
        low, high = sorted((viewer.id, connected_author.id))
        db.session.add(Connection(user_low_id=low, user_high_id=high))
        visible_post = Post(
            author_id=connected_author.id,
            content="A private connection-only Python note",
            audience="connections",
            moderation_state="visible",
        )
        blocked_post = Post(
            author_id=blocked_author.id,
            content="Python blocked note",
            audience="public",
            moderation_state="visible",
        )
        db.session.add_all(
            [
                visible_post,
                blocked_post,
                UserBlock(blocker_id=viewer.id, blocked_id=blocked_author.id),
            ]
        )
        db.session.commit()

        results = search_posts("python", viewer_id=viewer.id)

        self.assertEqual([visible_post.id], [item["id"] for item in results.items])
        self.assertNotIn(blocked_post.id, [item["id"] for item in results.items])
        anonymous_results = search_posts("python", viewer_id=None)
        self.assertNotIn(visible_post.id, [item["id"] for item in anonymous_results.items])
        self.assertEqual([blocked_post.id], [item["id"] for item in anonymous_results.items])

    def test_global_search_rejects_empty_queries_and_api_exposes_no_contacts(self):
        user, profile = self.make_user("Public Engineer")
        organization = self.make_organization("Public Engineering")
        self.make_job(user, organization, "Public Engineer")
        db.session.commit()

        with self.assertRaises(SearchError) as error:
            search_all("", viewer=None)
        self.assertEqual("EMPTY_QUERY", error.exception.code)

        client = self.app.test_client()
        empty_response = client.get("/api/v1/search")
        self.assertEqual(400, empty_response.status_code)
        suggestion_response = client.get("/api/v1/search/suggestions?q=Public")
        self.assertEqual(200, suggestion_response.status_code)
        suggestion_types = {
            item["type"]
            for item in suggestion_response.get_json()["suggestions"]
        }
        self.assertTrue({"person", "job", "company"} <= suggestion_types)
        result_response = client.get("/api/v1/search?q=Public")
        self.assertEqual(200, result_response.status_code)
        response_text = result_response.get_data(as_text=True)
        self.assertNotIn("private-contact@example.test", response_text)
        self.assertNotIn("0240000000", response_text)
        payload = result_response.get_json()
        self.assertTrue(payload["results"]["people"]["items"][0]["profile_url"].startswith("/professionals/"))
        self.assertTrue(payload["results"]["jobs"]["items"][0]["url"].startswith("/jobs/"))
        self.assertEqual(
            "/organizations/public-engineering",
            payload["results"]["companies"]["items"][0]["url"],
        )
        html_response = client.get("/search?q=Public")
        self.assertEqual(200, html_response.status_code)
        self.assertIn(b"Search result categories", html_response.data)
        self.assertIn(b"Organizations", html_response.data)
        self.assertIn(b">People<", html_response.data)
        self.assertIn(b"Public Engineer", html_response.data)
        self.assertIsNotNone(db.session.get(ProfessionalProfile, profile.id))


if __name__ == "__main__":
    unittest.main()
