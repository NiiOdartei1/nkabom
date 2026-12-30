from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, func

from app.extensions import db


class GhanaRegion(db.Model):
    __tablename__ = "ghana_regions"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(8), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False, unique=True)


class District(db.Model):
    __tablename__ = "ghana_districts"
    __table_args__ = (
        UniqueConstraint("region_id", "normalized_name", name="uq_district_region_name"),
        UniqueConstraint("id", "region_id", name="uq_district_id_region"),
    )

    id = db.Column(db.Integer, primary_key=True)
    region_id = db.Column(
        db.Integer,
        db.ForeignKey("ghana_regions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(120), nullable=False)
    normalized_name = db.Column(db.String(120), nullable=False)
    region = db.relationship("GhanaRegion")


class Locality(db.Model):
    __tablename__ = "ghana_localities"
    __table_args__ = (
        UniqueConstraint("district_id", "normalized_name", name="uq_locality_district_name"),
        UniqueConstraint("id", "district_id", name="uq_locality_id_district"),
    )

    id = db.Column(db.Integer, primary_key=True)
    district_id = db.Column(
        db.Integer,
        db.ForeignKey("ghana_districts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(120), nullable=False)
    normalized_name = db.Column(db.String(120), nullable=False)
    district = db.relationship("District")


class Industry(db.Model):
    __tablename__ = "professional_industries"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    normalized_name = db.Column(db.String(100), nullable=False, unique=True)


class ProfessionalInterest(db.Model):
    __tablename__ = "professional_interests"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    normalized_name = db.Column(db.String(100), nullable=False, unique=True)


class Skill(db.Model):
    __tablename__ = "professional_skills"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    normalized_name = db.Column(db.String(100), nullable=False, unique=True)
    category = db.Column(db.String(100))


class ProfessionalProfile(db.Model):
    __tablename__ = "professional_profiles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_id", "region_id"],
            ["ghana_districts.id", "ghana_districts.region_id"],
            name="fk_profile_district_region",
        ),
        ForeignKeyConstraint(
            ["locality_id", "district_id"],
            ["ghana_localities.id", "ghana_localities.district_id"],
            name="fk_profile_locality_district",
        ),
        CheckConstraint("visibility IN ('public', 'private')", name="ck_profile_visibility"),
        CheckConstraint("length(country_code) = 2", name="ck_profile_country_code"),
        Index("ix_professional_profiles_headline", "headline"),
        Index("ix_professional_profiles_industry", "industry_id"),
        Index("ix_professional_profiles_location", "country_code", "region_id", "district_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    headline = db.Column(db.String(160))
    about = db.Column(db.Text)
    profile_photo_key = db.Column(db.String(512))
    cover_photo_key = db.Column(db.String(512))
    country_code = db.Column(db.String(2), nullable=False, default="GH", server_default="GH")
    region_id = db.Column(db.Integer, db.ForeignKey("ghana_regions.id"))
    district_id = db.Column(db.Integer)
    locality_id = db.Column(db.Integer)
    industry_id = db.Column(db.Integer, db.ForeignKey("professional_industries.id"))
    phone_number = db.Column(db.String(40))
    visibility = db.Column(db.String(12), nullable=False, default="public", server_default="public")
    availability = db.Column(db.String(32), nullable=False, default="open_to_opportunities")
    show_location = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    show_phone_number = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    show_skills = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_employment = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_education = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_certifications = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    show_projects = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user = db.relationship("User", backref=db.backref("professional_profile", uselist=False))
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
    industry = db.relationship("Industry")
    skills = db.relationship(
        "ProfileSkill",
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="ProfileSkill.id",
    )
    employment_history = db.relationship(
        "EmploymentHistory",
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="EmploymentHistory.start_date.desc()",
    )
    education_history = db.relationship(
        "EducationHistory",
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="EducationHistory.start_date.desc()",
    )
    certifications = db.relationship(
        "Certification",
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="Certification.issue_date.desc()",
    )
    projects = db.relationship(
        "Project",
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by="Project.start_date.desc()",
    )
    interests = db.relationship(
        "ProfileInterest",
        back_populates="profile",
        cascade="all, delete-orphan",
    )
    employment_preferences = db.relationship(
        "EmploymentPreference",
        back_populates="profile",
        cascade="all, delete-orphan",
    )
    open_to_work_preference = db.relationship(
        "OpenToWorkPreference",
        back_populates="profile",
        cascade="all, delete-orphan",
        uselist=False,
    )
    languages = db.relationship(
        "ProfileLanguage",
        back_populates="profile",
        cascade="all, delete-orphan",
    )


class ProfileSkill(db.Model):
    __tablename__ = "profile_skills"
    __table_args__ = (
        UniqueConstraint("profile_id", "skill_id", name="uq_profile_skill"),
        CheckConstraint(
            "proficiency IN ('beginner', 'intermediate', 'advanced', 'expert')",
            name="ck_profile_skill_proficiency",
        ),
        CheckConstraint(
            "years_experience IS NULL OR years_experience BETWEEN 0 AND 80",
            name="ck_profile_skill_years",
        ),
        Index("ix_profile_skills_profile_featured", "profile_id", "featured"),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_skills.id", ondelete="RESTRICT"),
        nullable=False,
    )
    proficiency = db.Column(db.String(16), nullable=False)
    years_experience = db.Column(db.Integer)
    featured = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    profile = db.relationship("ProfessionalProfile", back_populates="skills")
    skill = db.relationship("Skill")


class ProfileInterest(db.Model):
    __tablename__ = "profile_interests"
    __table_args__ = (
        UniqueConstraint("profile_id", "interest_id", name="uq_profile_interest"),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    interest_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_interests.id", ondelete="RESTRICT"),
        nullable=False,
    )
    profile = db.relationship("ProfessionalProfile", back_populates="interests")
    interest = db.relationship("ProfessionalInterest")


class EmploymentHistory(db.Model):
    __tablename__ = "employment_history"
    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_employment_dates",
        ),
        CheckConstraint(
            "currently_working = false OR end_date IS NULL",
            name="ck_employment_current_end_date",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(160), nullable=False)
    organization = db.Column(db.String(160), nullable=False)
    employment_type = db.Column(db.String(32))
    location = db.Column(db.String(160))
    description = db.Column(db.Text)
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    currently_working = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    profile = db.relationship("ProfessionalProfile", back_populates="employment_history")


class EducationHistory(db.Model):
    __tablename__ = "education_history"
    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_education_dates",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    institution = db.Column(db.String(160), nullable=False)
    qualification = db.Column(db.String(160))
    field_of_study = db.Column(db.String(160))
    description = db.Column(db.Text)
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    profile = db.relationship("ProfessionalProfile", back_populates="education_history")


class Certification(db.Model):
    __tablename__ = "professional_certifications"
    __table_args__ = (
        CheckConstraint(
            "expiry_date IS NULL OR issue_date IS NULL OR expiry_date >= issue_date",
            name="ck_certification_dates",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(160), nullable=False)
    issuer = db.Column(db.String(160), nullable=False)
    issue_date = db.Column(db.Date)
    expiry_date = db.Column(db.Date)
    credential_url = db.Column(db.String(500))
    credential_id = db.Column(db.String(120))
    profile = db.relationship("ProfessionalProfile", back_populates="certifications")


class Project(db.Model):
    __tablename__ = "professional_projects"
    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_project_dates",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(160), nullable=False)
    role = db.Column(db.String(120))
    description = db.Column(db.Text)
    project_url = db.Column(db.String(500))
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    featured = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    profile = db.relationship("ProfessionalProfile", back_populates="projects")


class EmploymentPreference(db.Model):
    __tablename__ = "employment_preferences"
    __table_args__ = (
        UniqueConstraint("profile_id", "preference", name="uq_profile_employment_preference"),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    preference = db.Column(db.String(32), nullable=False)
    profile = db.relationship("ProfessionalProfile", back_populates="employment_preferences")


class OpenToWorkPreference(db.Model):
    __tablename__ = "open_to_work_preferences"
    __table_args__ = (
        UniqueConstraint("profile_id", name="uq_open_to_work_profile"),
        CheckConstraint(
            "start_date IN ('immediately', 'flexible')",
            name="ck_open_to_work_start_date",
        ),
        CheckConstraint(
            "visibility IN ('all_members', 'recruiters_only', 'private')",
            name="ck_open_to_work_visibility",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    start_date = db.Column(db.String(16), nullable=False)
    visibility = db.Column(db.String(20), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    profile = db.relationship("ProfessionalProfile", back_populates="open_to_work_preference")
    items = db.relationship(
        "OpenToWorkItem",
        back_populates="preference",
        cascade="all, delete-orphan",
        order_by="OpenToWorkItem.id",
    )


class OpenToWorkItem(db.Model):
    __tablename__ = "open_to_work_items"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('job_title', 'location', 'workplace', 'employment_type')",
            name="ck_open_to_work_item_kind",
        ),
        UniqueConstraint(
            "preference_id",
            "kind",
            "normalized_value",
            name="uq_open_to_work_item_value",
        ),
        Index("ix_open_to_work_item_kind_value", "kind", "normalized_value"),
    )

    id = db.Column(db.Integer, primary_key=True)
    preference_id = db.Column(
        db.Integer,
        db.ForeignKey("open_to_work_preferences.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind = db.Column(db.String(20), nullable=False)
    value = db.Column(db.String(120), nullable=False)
    normalized_value = db.Column(db.String(120), nullable=False)

    preference = db.relationship("OpenToWorkPreference", back_populates="items")


class Language(db.Model):
    __tablename__ = "professional_languages"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    normalized_name = db.Column(db.String(80), nullable=False, unique=True)


class ProfileLanguage(db.Model):
    __tablename__ = "profile_languages"
    __table_args__ = (
        UniqueConstraint("profile_id", "language_id", name="uq_profile_language"),
        CheckConstraint(
            "proficiency IN ('basic', 'conversational', 'professional', 'fluent', 'native')",
            name="ck_profile_language_proficiency",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    language_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_languages.id", ondelete="RESTRICT"),
        nullable=False,
    )
    proficiency = db.Column(db.String(20), nullable=False)
    profile = db.relationship("ProfessionalProfile", back_populates="languages")
    language = db.relationship("Language")