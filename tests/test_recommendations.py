import unittest
from datetime import datetime, timezone

from argon2 import PasswordHasher
from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following, UserBlock
from app.models.professional import (
    EmploymentHistory,
    GhanaRegion,
    Industry,
    ProfessionalInterest,
    ProfessionalProfile,
    ProfileInterest,
    ProfileSkill,
    Skill,
)
from app.recommendations.scoring import (
    DEFAULT_SIGNAL_WEIGHTS,
    ProfessionalSignals,
    normalize_label,
    score_professional_pair,
)
from app.recommendations.services import recommend_professionals


class ProfessionalDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(
            {
                "ENV": "development",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
                "SECRET_KEY": "test-key-not-for-production",
                "TESTING": True,
                "SESSION_PROTECTION": None,
                "WTF_CSRF_ENABLED": False,
            }
        )
        login_manager.session_protection = None

    @classmethod
    def tearDownClass(cls):
        pass

    def setUp(self):
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.session.remove()
        db.drop_all()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def make_person(
        self,
        name,
        *,
        visibility="public",
        active=True,
        verified=True,
        suspended=False,
        **profile_values,
    ):
        user = User(
            email=f"{name.lower().replace(' ', '.')}.{id(self)}@example.test",
            full_name=name,
            password_hash="not-used-by-tests",
            account_active=active,
            email_verified_at=datetime.now(timezone.utc) if verified else None,
            suspended_at=datetime.now(timezone.utc) if suspended else None,
        )
        db.session.add(user)
        db.session.flush()
        profile = ProfessionalProfile(
            user_id=user.id,
            visibility=visibility,
            **profile_values,
        )
        db.session.add(profile)
        db.session.flush()
        return user, profile

    def add_skill(self, profile, name):
        normalized = name.casefold().strip()
        skill = db.session.scalar(
            db.select(Skill).where(Skill.normalized_name == normalized)
        )
        if skill is None:
            skill = Skill(name=name, normalized_name=normalized)
            db.session.add(skill)
            db.session.flush()
        db.session.add(
            ProfileSkill(
                profile_id=profile.id,
                skill_id=skill.id,
                proficiency="advanced",
            )
        )
        db.session.flush()

    def add_interest(self, profile, name):
        normalized = name.casefold().strip()
        interest = db.session.scalar(
            db.select(ProfessionalInterest).where(
                ProfessionalInterest.normalized_name == normalized
            )
        )
        if interest is None:
            interest = ProfessionalInterest(name=name, normalized_name=normalized)
            db.session.add(interest)
            db.session.flush()
        db.session.add(ProfileInterest(profile_id=profile.id, interest_id=interest.id))
        db.session.flush()

    def add_industry(self, profile, name="Technology"):
        normalized = name.casefold().strip()
        industry = db.session.scalar(
            db.select(Industry).where(Industry.normalized_name == normalized)
        )
        if industry is None:
            industry = Industry(name=name, normalized_name=normalized)
            db.session.add(industry)
            db.session.flush()
        profile.industry_id = industry.id
        db.session.flush()

    def add_region(self, profile, code="GR1", name="Region One"):
        region = db.session.scalar(
            db.select(GhanaRegion).where(GhanaRegion.code == code)
        )
        if region is None:
            region = GhanaRegion(code=code, name=name)
            db.session.add(region)
            db.session.flush()
        profile.country_code = "GH"
        profile.region_id = region.id
        profile.show_location = True
        db.session.flush()

    def add_experience(self, profile, title):
        db.session.add(
            EmploymentHistory(
                profile_id=profile.id,
                title=title,
                organization="Example Employer",
                currently_working=True,
            )
        )
        db.session.flush()

    def connect(self, first, second):
        low_id, high_id = sorted((first.id, second.id))
        db.session.add(Connection(user_low_id=low_id, user_high_id=high_id))
        db.session.flush()

    def request_connection(self, first, second):
        low_id, high_id = sorted((first.id, second.id))
        db.session.add(
            ConnectionRequest(
                requester_id=first.id,
                recipient_id=second.id,
                pair_low_id=low_id,
                pair_high_id=high_id,
                status="pending",
            )
        )
        db.session.flush()

    def recommend(self, viewer_id, **kwargs):
        with self.app.test_request_context("/"):
            return recommend_professionals(viewer_id, **kwargs)

    def test_weighted_signals_produce_actual_explanations(self):
        viewer, viewer_profile = self.make_person(
            "Viewer",
            headline="Data professional",
            about="Builds analytics products",
        )
        candidate, candidate_profile = self.make_person(
            "Candidate",
            headline="Experienced data professional",
            about="Builds data systems",
        )
        for skill in ("Python", "SQL"):
            self.add_skill(viewer_profile, skill)
            self.add_skill(candidate_profile, skill)
        self.add_interest(viewer_profile, "Data Science")
        self.add_interest(candidate_profile, "Data Science")
        self.add_industry(viewer_profile)
        self.add_industry(candidate_profile)
        self.add_region(viewer_profile)
        self.add_region(candidate_profile)
        self.add_experience(viewer_profile, "Data Engineer")
        self.add_experience(candidate_profile, "Senior Data Engineer")
        mutual, _ = self.make_person("Mutual")
        self.connect(viewer, mutual)
        self.connect(candidate, mutual)

        result = self.recommend(viewer.id)

        self.assertEqual([candidate.id], [item["id"] for item in result.items])
        explanation = result.items[0]["explanation"]
        self.assertIn("Shares 2 professional skills", explanation)
        self.assertIn("professional interest", explanation)
        self.assertNotIn("score", result.items[0])

    def test_default_weights_total_one_hundred_and_bound_single_signal_influence(self):
        self.assertEqual(100, sum(DEFAULT_SIGNAL_WEIGHTS.values()))
        viewer = ProfessionalSignals(
            skills=frozenset({"python"}),
            interests=frozenset(),
            industry_id=None,
            experience_terms=None,
            location=None,
            profile_completeness=0.0,
        )
        candidate = ProfessionalSignals(
            skills=frozenset({"python"}),
            interests=frozenset(),
            industry_id=None,
            experience_terms=None,
            location=None,
            profile_completeness=0.0,
        )

        result = score_professional_pair(viewer, candidate)

        self.assertEqual(0.3, result.score)
        self.assertEqual(0.3, DEFAULT_SIGNAL_WEIGHTS["skills"] / 100)

    def test_weight_overrides_are_normalized_and_invalid_values_fail_explicitly(self):
        signals = ProfessionalSignals(
            skills=frozenset({"python"}),
            interests=frozenset(),
            industry_id=None,
            experience_terms=None,
            location=None,
            profile_completeness=0.0,
        )

        result = score_professional_pair(
            signals,
            signals,
            weights={name: (100 if name == "skills" else 0) for name in DEFAULT_SIGNAL_WEIGHTS},
        )

        self.assertEqual(1.0, result.score)
        with self.assertRaises(ValueError):
            score_professional_pair(
                signals,
                signals,
                weights={"skills": float("inf")},
            )

    def test_equivalent_duplicate_skill_labels_are_counted_once(self):
        labels = {
            normalize_label("Python"),
            normalize_label(" PYTHON "),
        }

        self.assertEqual({"python"}, labels)

    def test_each_signal_can_rank_when_other_signals_are_unavailable(self):
        signal_cases = (
            ("skills", "Shares 1 professional skill"),
            ("interests", "Shares 1 professional interest"),
            ("industry", "Works in your industry"),
            ("experience", "experience related to your professional background"),
            ("location", "publicly visible location"),
        )
        for signal, expected_reason in signal_cases:
            with self.subTest(signal=signal):
                db.session.remove()
                db.drop_all()
                db.create_all()
                viewer, viewer_profile = self.make_person("Viewer")
                candidate, candidate_profile = self.make_person("Candidate")
                if signal == "skills":
                    self.add_skill(viewer_profile, "Python")
                    self.add_skill(candidate_profile, "Python")
                elif signal == "interests":
                    self.add_interest(viewer_profile, "Design")
                    self.add_interest(candidate_profile, "Design")
                elif signal == "industry":
                    self.add_industry(viewer_profile)
                    self.add_industry(candidate_profile)
                elif signal == "experience":
                    self.add_experience(viewer_profile, "Product Manager")
                    self.add_experience(candidate_profile, "Senior Product Manager")
                elif signal == "location":
                    self.add_region(viewer_profile)
                    self.add_region(candidate_profile)

                page = self.recommend(viewer.id)

                self.assertEqual(1, len(page.items))
                self.assertIn(expected_reason, page.items[0]["explanation"])

    def test_mutual_connection_reason_counts_only_discoverable_mutual_profiles(self):
        viewer, _ = self.make_person("Viewer")
        candidate, _ = self.make_person("Candidate")
        mutual, _ = self.make_person("Mutual")
        hidden_mutual, _ = self.make_person("Hidden Mutual", visibility="private")
        blocked_mutual, _ = self.make_person("Blocked Mutual")
        self.connect(viewer, mutual)
        self.connect(candidate, mutual)
        self.connect(viewer, hidden_mutual)
        self.connect(candidate, hidden_mutual)
        self.connect(viewer, blocked_mutual)
        self.connect(candidate, blocked_mutual)
        db.session.add(UserBlock(blocker_id=candidate.id, blocked_id=blocked_mutual.id))
        db.session.flush()

        result = self.recommend(viewer.id)

        self.assertIn("You have 1 mutual connection", result.items[0]["explanation"])

    def test_candidate_with_hidden_skills_and_experience_never_leaks_them(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person(
            "Candidate",
            show_skills=False,
            show_employment=False,
        )
        self.add_skill(viewer_profile, "ConfidentialSkill")
        self.add_skill(candidate_profile, "ConfidentialSkill")
        self.add_experience(viewer_profile, "Confidential Role")
        self.add_experience(candidate_profile, "Confidential Role")

        result = self.recommend(viewer.id)

        self.assertEqual(1, len(result.items))
        self.assertNotIn("ConfidentialSkill", result.items[0]["explanation"])
        self.assertNotIn("Confidential Role", result.items[0]["explanation"])

    def test_private_location_is_not_used_or_returned(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person(
            "Candidate",
            region_id=None,
            show_location=False,
        )
        self.add_region(viewer_profile)

        result = self.recommend(viewer.id)

        self.assertIsNone(result.items[0]["location"])
        self.assertNotIn("location", result.items[0]["explanation"].lower())

    def test_cold_start_and_profiles_without_matches_still_return_candidates(self):
        viewer, _ = self.make_person("New User")
        candidate, _ = self.make_person(
            "Public Professional",
            headline="",
            about="",
        )

        result = self.recommend(viewer.id)

        self.assertEqual([candidate.id], [item["id"] for item in result.items])
        self.assertIn("No close profile match", result.items[0]["explanation"])

    def test_incomplete_profiles_are_not_discarded(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person(
            "Incomplete",
            headline="",
            about="",
        )
        self.add_skill(viewer_profile, "Python")
        self.add_skill(candidate_profile, "Python")

        result = self.recommend(viewer.id)

        self.assertEqual([candidate.id], [item["id"] for item in result.items])
        self.assertIn("professional skill", result.items[0]["explanation"])

    def test_ineligible_profiles_are_excluded(self):
        viewer, _ = self.make_person("Viewer")
        candidates = [
            self.make_person("Private", visibility="private")[0],
            self.make_person("Inactive", active=False)[0],
            self.make_person("Unverified", verified=False)[0],
            self.make_person("Suspended", suspended=True)[0],
        ]
        public, _ = self.make_person("Eligible")
        db.session.flush()

        result = self.recommend(viewer.id)

        self.assertEqual([public.id], [item["id"] for item in result.items])
        self.assertTrue(all(person.id not in [item["id"] for item in result.items] for person in candidates))

    def test_blocks_connections_and_pending_requests_are_excluded(self):
        viewer, _ = self.make_person("Viewer")
        blocked, _ = self.make_person("Blocked")
        block_viewer, _ = self.make_person("Block Viewer")
        connected, _ = self.make_person("Connected")
        pending, _ = self.make_person("Pending")
        eligible, _ = self.make_person("Eligible")
        db.session.add_all(
            [
                UserBlock(blocker_id=viewer.id, blocked_id=blocked.id),
                UserBlock(blocker_id=block_viewer.id, blocked_id=viewer.id),
            ]
        )
        self.connect(viewer, connected)
        self.request_connection(viewer, pending)

        result = self.recommend(viewer.id)
        result_ids = {item["id"] for item in result.items}

        self.assertEqual({eligible.id}, result_ids)

    def test_follow_recommendations_exclude_followed_profiles(self):
        viewer, _ = self.make_person("Viewer")
        followed, _ = self.make_person("Followed")
        eligible, _ = self.make_person("Eligible")
        db.session.add(Following(follower_id=viewer.id, followed_id=followed.id))
        db.session.flush()

        result = self.recommend(viewer.id)

        self.assertEqual([eligible.id], [item["id"] for item in result.items])

    def test_deterministic_ranking_pagination_and_duplicate_prevention(self):
        viewer, viewer_profile = self.make_person("Viewer")
        strong, strong_profile = self.make_person("Strong")
        weak, _ = self.make_person("Weak")
        self.add_skill(viewer_profile, "Python")
        self.add_skill(strong_profile, "Python")
        self.add_industry(viewer_profile)

        first = self.recommend(viewer.id, page=1, per_page=1)
        second = self.recommend(viewer.id, page=1, per_page=1)
        next_page = self.recommend(viewer.id, page=2, per_page=1)

        self.assertEqual(strong.id, first.items[0]["id"])
        self.assertEqual(first.items[0]["id"], second.items[0]["id"])
        self.assertEqual(weak.id, next_page.items[0]["id"])
        self.assertNotEqual(first.items[0]["id"], next_page.items[0]["id"])
        self.assertEqual(2, first.total)
        self.assertTrue(first.has_next)
        self.assertFalse(next_page.has_next)

    def test_reference_profile_is_public_and_excluded_from_its_own_suggestions(self):
        anchor, _ = self.make_person("Anchor")
        candidate, _ = self.make_person("Candidate")
        private_anchor, _ = self.make_person("Private Anchor", visibility="private")

        public_page = self.recommend(None, reference_profile_id=anchor.id)
        private_page = self.recommend(None, reference_profile_id=private_anchor.id)

        self.assertEqual([candidate.id], [item["id"] for item in public_page.items])
        self.assertEqual([], private_page.items)

    def test_api_requires_authentication_and_serializes_paginated_explanations(self):
        viewer, viewer_profile = self.make_person("Viewer")
        candidate, candidate_profile = self.make_person("Candidate")
        self.add_skill(viewer_profile, "Python")
        self.add_skill(candidate_profile, "Python")
        unauthorized = self.app.test_client().get(
            "/api/v1/recommendations/professionals"
        )
        self.assertEqual(401, unauthorized.status_code, unauthorized.get_data(as_text=True)[:400])

        client = self.app.test_client()
        viewer.password_hash = PasswordHasher().hash("TestPassword123!")
        viewer.email = "viewer@example.com"
        db.session.commit()
        login = client.post(
            "/login",
            data={
                "email": viewer.email,
                "password": "TestPassword123!",
                "remember": "",
                "submit": "Sign in",
            },
        )
        self.assertEqual(302, login.status_code, login.get_data(as_text=True)[:400])
        response = client.get(
            "/api/v1/recommendations/professionals?page=1&per_page=1"
        )

        self.assertEqual(200, response.status_code, response.get_data(as_text=True)[:400])
        body = response.get_json()
        self.assertEqual(candidate.id, body["recommendations"][0]["id"])
        self.assertIn("explanation", body["recommendations"][0])
        self.assertNotIn("score", body["recommendations"][0])
        self.assertEqual(1, body["pagination"]["page"])
        self.assertEqual(1, body["pagination"]["total"])

    def test_api_rejects_invalid_pagination(self):
        viewer, _ = self.make_person("Viewer")
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = viewer.get_id()
            session["_fresh"] = True

        response = client.get(
            "/api/v1/recommendations/professionals?page=0&per_page=51"
        )

        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "INVALID_PAGINATION",
            response.get_json()["error"]["code"],
        )

    def test_feed_and_profile_pages_render_centralized_recommendations(self):
        viewer, viewer_profile = self.make_person(
            "Viewer",
            headline="Engineer",
        )
        candidate, candidate_profile = self.make_person("Candidate")
        self.add_skill(viewer_profile, "Python")
        self.add_skill(candidate_profile, "Python")
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = viewer.get_id()
            session["_fresh"] = True

        feed = client.get("/feed")
        profile = client.get(f"/professionals/{viewer.id}")

        self.assertEqual(200, feed.status_code)
        self.assertEqual(200, profile.status_code)
        self.assertIn(b"Shares 1 professional skill", feed.data)
        self.assertIn(b"Shares 1 professional skill", profile.data)

    def test_recommendation_query_count_is_bounded_as_candidates_grow(self):
        viewer, viewer_profile = self.make_person("Viewer")
        self.add_skill(viewer_profile, "Python")
        for index in range(8):
            _, profile = self.make_person(f"Candidate {index}")
            self.add_skill(profile, "Python")
        db.session.flush()
        statement_count = 0

        def count_statements(*args, **kwargs):
            nonlocal statement_count
            statement_count += 1

        event.listen(db.engine, "before_cursor_execute", count_statements)
        try:
            self.recommend(viewer.id)
        finally:
            event.remove(db.engine, "before_cursor_execute", count_statements)

        self.assertLessEqual(statement_count, 13)


if __name__ == "__main__":
    unittest.main()
