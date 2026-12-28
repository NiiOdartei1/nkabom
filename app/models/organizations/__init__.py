from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint

from app.extensions import db


class Organization(db.Model):
    __tablename__ = "organizations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_id", "region_id"],
            ["ghana_districts.id", "ghana_districts.region_id"],
            name="fk_organization_district_region",
        ),
        ForeignKeyConstraint(
            ["locality_id", "district_id"],
            ["ghana_localities.id", "ghana_localities.district_id"],
            name="fk_organization_locality_district",
        ),
        CheckConstraint(
            "visibility IN ('public', 'private')",
            name="ck_organization_visibility",
        ),
        CheckConstraint(
            "organization_type IN ('company', 'nonprofit', 'government', "
            "'education', 'cooperative', 'sole_proprietorship', 'other')",
            name="ck_organization_type",
        ),
        CheckConstraint(
            "size IS NULL OR size IN ('1-10', '11-50', '51-200', '201-500', "
            "'501-1000', '1000+')",
            name="ck_organization_size",
        ),
        CheckConstraint(
            "year_established IS NULL OR year_established BETWEEN 1800 AND 2200",
            name="ck_organization_year_established",
        ),
        Index("ix_organizations_visibility_name", "visibility", "name"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    normalized_name = db.Column(db.String(160), nullable=False, unique=True)
    slug = db.Column(db.String(180), nullable=False, unique=True)
    description = db.Column(db.Text)
    logo_key = db.Column(db.String(512))
    cover_key = db.Column(db.String(512))
    industry_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_industries.id", ondelete="SET NULL"),
    )
    organization_type = db.Column(
        db.String(32),
        nullable=False,
        default="company",
        server_default="company",
    )
    website = db.Column(db.String(500))
    contact_email = db.Column(db.String(254))
    contact_phone = db.Column(db.String(40))
    size = db.Column(db.String(16))
    year_established = db.Column(db.Integer)
    country_code = db.Column(db.String(2), nullable=False, default="GH", server_default="GH")
    region_id = db.Column(db.Integer, db.ForeignKey("ghana_regions.id", ondelete="SET NULL"))
    district_id = db.Column(db.Integer)
    locality_id = db.Column(db.Integer)
    visibility = db.Column(db.String(12), nullable=False, default="public", server_default="public")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    industry = db.relationship("Industry")
    region = db.relationship("GhanaRegion")
    district = db.relationship(
        "District",
        foreign_keys=[district_id, region_id],
        overlaps="region",
    )
    locality = db.relationship(
        "Locality",
        foreign_keys=[locality_id, district_id],
        overlaps="district,region",
    )
    memberships = db.relationship(
        "OrganizationMembership",
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    jobs = db.relationship(
        "Job",
        back_populates="organization",
        cascade="all, delete-orphan",
    )


class OrganizationMembership(db.Model):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_organization_member"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'recruiter', 'member')",
            name="ck_organization_member_role",
        ),
        Index("ix_organization_memberships_user_active", "user_id", "active"),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="member", server_default="member")
    active = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    organization = db.relationship("Organization", back_populates="memberships")
    user = db.relationship("User")
