import unittest
from pathlib import Path
from urllib.parse import unquote

from app import create_app


class PublicBrandingAssetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(
            {
                "ENV": "production",
                "SQLALCHEMY_DATABASE_URI": (
                    "postgresql+psycopg://user:password@localhost/nkabom_test"
                ),
                "SECRET_KEY": "public-branding-assets-test-secret-key",
                "PUBLIC_BASE_URL": "https://example.test",
                "TESTING": True,
            }
        )

    def test_public_homepage_uses_local_photography_and_supplied_footer_branding(self):
        response = self.app.test_client().get("/")

        self.assertEqual(200, response.status_code)
        html = unquote(response.get_data(as_text=True))
        self.assertIn("ghanaian-professional.jpg", html)
        self.assertIn("ghanaian-student-group.jpg", html)
        self.assertIn("Kaeme", html)
        self.assertIn("Dr Josiah Sarpong", html)
        self.assertIn("Unsplash License", html)
        self.assertIn("Nkabom_ Connect, Network, Grow.png", html)

    def test_favicon_serves_the_supplied_connection_icon_png(self):
        response = self.app.test_client().get("/favicon.ico")
        icon_path = (
            Path(__file__).resolve().parents[1]
            / "app"
            / "static"
            / "images"
            / "Nkabom Connection Icon.png"
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("image/png", response.mimetype)
        response_data = response.data
        response.close()
        self.assertEqual(icon_path.read_bytes(), response_data)

    def test_landing_page_group_photos_are_served_from_local_static_assets(self):
        client = self.app.test_client()

        for image_name in (
            "ghanaian-professional.jpg",
            "ghanaian-student-group.jpg",
        ):
            with self.subTest(image_name=image_name):
                response = client.get(f"/static/images/{image_name}")

                self.assertEqual(200, response.status_code)
                self.assertEqual("image/jpeg", response.mimetype)
                response.close()


if __name__ == "__main__":
    unittest.main()
