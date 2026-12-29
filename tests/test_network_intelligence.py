import unittest
from datetime import datetime, timezone

from argon2 import PasswordHasher
from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following, UserBlock
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import (
    EmploymentHistory,
    Industry,
    ProfessionalInterest,
    ProfessionalProfile,
    ProfileInterest,
    ProfileSkill,
    Skill,
)
from app.recommendations.network_scoring import (
    DEFAULT_NETWORK_WEIGHTS,
    NetworkCandidateSignals,
    NetworkViewerSignals,
    normalize_network_weights,
    score_network_candidate,
)
from app.recommendations.network_services import recommend_network


class NetworkIntelligenceTests(unittest.TestCase):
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

    def make_person(self, name, *, visibility="public", active=True,
                    verified=True, suspended=False, show_skills=True,
                    show_employment=True, show_location=True):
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
            headline=f"{name} professional",
            about="Professional summary",
            visibility=visibility,
            show_skills=show_skills,
            show_employment=show_employment,
            show_location=show_location,
        )
        db.session.add(profile)
        db.session.flush()
        return user, profile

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
        ))
        db.session.flush()

    def add_interest(self, profile, name):
        interest = db.session.scalar(
            db.select(ProfessionalInterest).where(
                ProfessionalInterest.normalized_name == name.casefold()
            )
        )
        if interest is None:
            interest = ProfessionalInterest(
                name=name,
                normalized_name=name.casefold(),
            )
            db.session.add(interest)
            db.session.flush()
        db.session.add(ProfileInterest(
            profile_id=profile.id,
            interest_id=interest.id,
        ))
        db.session.flush()

    def add_industry(self, profile, name="Technology"):
        industry = db.session.scalar(
            db.select(Industry).where(Industry.normalized_name == name.casefold())
        )
        if industry is None:
            industry = Industry(name=name, normalized_name=name.casefold())
            db.session.add(industry)
            db.session.flush()
        profile.industry_id = industry.id
        db.session.flush()

    def add_employment(self, profile, title):
        db.session.add(EmploymentHistory(
            profile_id=profile.id,
            title=title,
            organization="Example",
            currently_working=True,
        ))
        db.session.flush()

    def make_public_organization(self, name):
        organization = Organization(
            name=name,
            normalized_name=name.casefold(),
            slug=name.lower().replace(" ", "-"),
            visibility="public",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        return organization

    def add_membership(self, user, organization):
        db.session.add(OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="member",
            active=True,
        ))
        db.session.flush()

    def connect(self, first, second):
        low, high = sorted((first.id, second.id))
        db.session.add(Connection(user_low_id=low, user_high_id=high))
        db.session.flush()

    def test_weights_total_and_invalid_weights(self):
        self.assertEqual(100, sum(DEFAULT_NETWORK_WEIGHTS.values()))
        with self.assertRaises(ValueError):
            normalize_network_weights({"unknown": 10})
        with self.assertRaises(ValueError):
            normalize_network_weights({"mutual_connections": -1})

    def test_mutual_connections_rank_higher_than_no_mutuals(self):
        viewer, viewer_profile = self.make_person("Viewer")
        strong, strong_profile = self.make_person("Strong")
        weak, weak_profile = self.make_person("Weak")
        mutual, _ = self.make_person("Mutual")
        self.connect(viewer, mutual)
        self.connect(strong, mutual)

        result = recommend_network(viewer.id)
        ids = [item["id"] for item in result.items]

        self.assertEqual(strong.id, ids[0])
        self.assertIn("mutual connection", result.items[0]["explanation"].lower())

    def test_shared_organization_is_ranked_and_explained(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person("Candidate")
        organization = self.make_public_organization("Public Network Org")
        self.add_membership(viewer, organization)
        self.add_membership(candidate, organization)

        result = recommend_network(viewer.id)

        self.assertIn("organization", result.items[0]["explanation"].lower())
        self.assertIn("Shared Organization Connections", result.categories)

    def test_shared_skills_industry_interests_and_experience(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person("Candidate")
        self.add_skill(viewer_profile, "Python")
        self.add_skill(candidate_profile, "Python")
        self.add_interest(viewer_profile, "Open Source")
        self.add_interest(candidate_profile, "Open Source")
        self.add_industry(viewer_profile)
        self.add_industry(candidate_profile)
        self.add_employment(viewer_profile, "Python Engineer")
        self.add_employment(candidate_profile, "Senior Python Engineer")

        result = recommend_network(viewer.id)

        text = result.items[0]["explanation"].lower()
        self.assertIn("skill", text)
        self.assertIn("interest", text)
        self.assertIn("Professionals in Your Industry", result.items[0]["categories"])

    def test_second_degree_relationship_is_detected(self):
        viewer, _ = self.make_person("Viewer")
        bridge, _ = self.make_person("Bridge")
        bridge_two, _ = self.make_person("Bridge Two")
        candidate, _ = self.make_person("Candidate")
        self.connect(viewer, bridge)
        self.connect(bridge_two, candidate)

        result = recommend_network(viewer.id)
        candidate_item = next(item for item in result.items if item["id"] == candidate.id)

        self.assertIn("extended network", candidate_item["explanation"].lower())
        self.assertIn("Professionals in Your Extended Network", candidate_item["categories"])

    def test_follow_based_relevance_is_detected(self):
        viewer, _ = self.make_person("Viewer")
        bridge, _ = self.make_person("Bridge")
        candidate, _ = self.make_person("Candidate")
        self.connect(viewer, bridge)
        db.session.add(Following(follower_id=bridge.id, followed_id=candidate.id))
        db.session.flush()

        result = recommend_network(viewer.id)

        self.assertIn("followed", result.items[0]["explanation"].lower())

    def test_location_visibility_and_private_profiles(self):
        viewer, viewer_profile = self.make_person("Viewer")
        visible, visible_profile = self.make_person("Visible")
        private, _ = self.make_person("Private", visibility="private")
        visible_profile.region_id = 1
        viewer_profile.region_id = 1
        visible_profile.show_location = True
        viewer_profile.show_location = True

        result = recommend_network(viewer.id)
        ids = {item["id"] for item in result.items}

        self.assertIn(visible.id, ids)
        self.assertNotIn(private.id, ids)

    def test_hidden_skill_and_employment_fields_are_not_exposed(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person(
            "Hidden",
            show_skills=False,
            show_employment=False,
        )
        self.add_skill(viewer_profile, "ConfidentialSkill")
        self.add_skill(candidate_profile, "ConfidentialSkill")
        self.add_employment(viewer_profile, "Confidential Role")
        self.add_employment(candidate_profile, "Confidential Role")

        result = recommend_network(viewer.id)
        item = next(item for item in result.items if item["id"] == candidate.id)

        self.assertNotIn("ConfidentialSkill", item["explanation"])
        self.assertNotIn("Confidential Role", item["explanation"])

    def test_blocks_connections_and_pending_requests_are_excluded(self):
        viewer, _ = self.make_person("Viewer")
        blocked, _ = self.make_person("Blocked")
        block_viewer, _ = self.make_person("Block Viewer")
        connected, _ = self.make_person("Connected")
        incoming, _ = self.make_person("Incoming")
        outgoing, _ = self.make_person("Outgoing")
        eligible, _ = self.make_person("Eligible")
        db.session.add_all([
            UserBlock(blocker_id=viewer.id, blocked_id=blocked.id),
            UserBlock(blocker_id=block_viewer.id, blocked_id=viewer.id),
        ])
        self.connect(viewer, connected)
        low, high = sorted((viewer.id, incoming.id))
        db.session.add(ConnectionRequest(
            requester_id=incoming.id,
            recipient_id=viewer.id,
            pair_low_id=low,
            pair_high_id=high,
            status="pending",
        ))
        low, high = sorted((viewer.id, outgoing.id))
        db.session.add(ConnectionRequest(
            requester_id=viewer.id,
            recipient_id=outgoing.id,
            pair_low_id=low,
            pair_high_id=high,
            status="pending",
        ))
        db.session.flush()

        result = recommend_network(viewer.id)
        ids = {item["id"] for item in result.items}

        self.assertEqual({eligible.id}, ids)

    def test_inactive_unverified_suspended_and_private_candidates_excluded(self):
        viewer, _ = self.make_person("Viewer")
        private, _ = self.make_person("Private", visibility="private")
        inactive, _ = self.make_person("Inactive", active=False)
        unverified, _ = self.make_person("Unverified", verified=False)
        suspended, _ = self.make_person("Suspended", suspended=True)
        eligible, _ = self.make_person("Eligible")

        result = recommend_network(viewer.id)
        ids = {item["id"] for item in result.items}

        self.assertEqual({eligible.id}, ids)
        self.assertNotIn(private.id, ids)
        self.assertNotIn(inactive.id, ids)
        self.assertNotIn(unverified.id, ids)
        self.assertNotIn(suspended.id, ids)

    def test_private_organization_membership_not_revealed(self):
        viewer, _ = self.make_person("Viewer")
        candidate, _ = self.make_person("Candidate")
        organization = Organization(
            name="Private Org",
            normalized_name="private org",
            slug="private-org",
            visibility="private",
            organization_type="company",
        )
        db.session.add(organization)
        db.session.flush()
        self.add_membership(viewer, organization)
        self.add_membership(candidate, organization)

        result = recommend_network(viewer.id)

        self.assertNotIn(
            "organization",
            result.items[0]["explanation"].lower(),
        )
        self.assertNotIn("Shared Organization Connections", result.categories)

    def test_cold_start_profile_still_gets_results(self):
        viewer, _ = self.make_person("New")
        candidate, _ = self.make_person("Candidate")

        result = recommend_network(viewer.id)

        self.assertEqual([candidate.id], [item["id"] for item in result.items])
        self.assertTrue(result.items[0]["explanation"])

    def test_duplicate_prevention_deterministic_order_and_pagination(self):
        viewer, viewer_profile = self.make_person("Viewer")
        strong, strong_profile = self.make_person("Strong")
        weak, weak_profile = self.make_person("Weak")
        self.add_skill(viewer_profile, "Python")
        self.add_skill(strong_profile, "Python")

        first = recommend_network(viewer.id, page=1, per_page=1)
        second = recommend_network(viewer.id, page=1, per_page=1)
        next_page = recommend_network(viewer.id, page=2, per_page=1)

        self.assertEqual(first.items, second.items)
        self.assertEqual(1, len({item["id"] for item in first.items}))
        self.assertEqual(strong.id, first.items[0]["id"])
        self.assertNotEqual(first.items[0]["id"], next_page.items[0]["id"])

    def test_api_authentication_pagination_and_serialization(self):
        viewer, _ = self.make_person("Viewer")
        self.make_person("Candidate")
        client = self.app.test_client()

        unauthorized = client.get("/api/v1/recommendations/network")
        self.assertEqual(401, unauthorized.status_code)

        viewer.password_hash = PasswordHasher().hash("TestPassword123!")
        viewer.email = "network-api@example.test"
        db.session.commit()
        login = client.post("/api/v1/auth/login", json={
            "email": viewer.email,
            "password": "TestPassword123!",
            "remember": False,
        })
        self.assertEqual(200, login.status_code)
        response = client.get("/api/v1/recommendations/network?page=1&per_page=1")
        invalid = client.get("/api/v1/recommendations/network?page=0&per_page=51")
        categories = client.get("/api/v1/recommendations/network/categories")

        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertIn("recommendations", body)
        self.assertIn("explanation", body["recommendations"][0])
        self.assertNotIn("score", body["recommendations"][0])
        self.assertEqual(400, invalid.status_code)
        self.assertIn("categories", categories.get_json())

    def test_query_count_is_bounded_as_candidates_grow(self):
        viewer, viewer_profile = self.make_person("Viewer")
        self.add_skill(viewer_profile, "Python")
        for index in range(12):
            _, profile = self.make_person(f"Candidate {index}")
            self.add_skill(profile, "Python")
        db.session.flush()

        count = 0
        def counter(*args, **kwargs):
            nonlocal count
            count += 1

        event.listen(db.engine, "before_cursor_execute", counter)
        try:
            recommend_network(viewer.id)
        finally:
            event.remove(db.engine, "before_cursor_execute", counter)

        self.assertLessEqual(count, 30)


if __name__ == "__main__":
    unittest.main()
