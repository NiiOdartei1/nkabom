from sqlalchemy import func

from app.extensions import db


class RecommendationEngineSetting(db.Model):
    __tablename__ = "recommendation_engine_settings"

    engine_key = db.Column(db.String(48), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    weights = db.Column(db.JSON)
    updated_by_id = db.Column(
        db.Integer,
        db.ForeignKey("administrators.id", ondelete="SET NULL"),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

