from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint

from app.extensions import db


class Job(db.Model):
    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_id", "region_id"],
            ["ghana_districts.id", "ghana_districts.region_id"],
            name="fk_job_district_region",
        ),
        CheckConstraint(
            "employment_type IN ('full_time', 'part_time', 'contract', 'temporary', "
            "'internship', 'apprenticeship', 'graduate_trainee', 'freelance')",
            name="ck_job_employment_type",
        ),
        CheckConstraint(
            "work_arrangement IN ('on_site', 'hybrid', 'remote')",
            name="ck_job_work_arrangement",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'paused', 'closed', 'archived')",
            name="ck_job_status",
        ),
        CheckConstraint(
            "salary_min IS NULL OR salary_min >= 0",
            name="ck_job_salary_min_nonnegative",
        ),
        CheckConstraint(
            "salary_max IS NULL OR salary_max >= 0",
            name="ck_job_salary_max_nonnegative",
        ),
        CheckConstraint(
            "salary_min IS NULL OR salary_max IS NULL OR salary_max >= salary_min",
            name="ck_job_salary_order",
        ),
        CheckConstraint(
            "min_experience_years IS NULL OR min_experience_years BETWEEN 0 AND 80",
            name="ck_job_min_experience",
        ),
        CheckConstraint(
            "max_experience_years IS NULL OR max_experience_years BETWEEN 0 AND 80",
            name="ck_job_max_experience",
        ),
        CheckConstraint(
            "min_experience_years IS NULL OR max_experience_years IS NULL "
            "OR max_experience_years >= min_experience_years",
            name="ck_job_experience_order",
        ),
        Index("ix_jobs_status_deadline_created", "status", "application_deadline", "created_at"),
        Index("ix_jobs_organization_status", "organization_id", "status", "created_at"),
        Index("ix_jobs_title", "title"),
        Index("ix_jobs_industry", "industry_id"),
        Index("ix_jobs_region_district", "region_id", "district_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    industry_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_industries.id", ondelete="SET NULL"),
    )
    title = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, nullable=False)
    responsibilities = db.Column(db.Text)
    qualifications = db.Column(db.Text)
    experience_description = db.Column(db.String(500))
    min_experience_years = db.Column(db.Integer)
    max_experience_years = db.Column(db.Integer)
    employment_type = db.Column(db.String(24), nullable=False)
    work_arrangement = db.Column(db.String(12), nullable=False)
    location = db.Column(db.String(160))
    region_id = db.Column(db.Integer, db.ForeignKey("ghana_regions.id", ondelete="SET NULL"))
    district_id = db.Column(db.Integer)
    salary_min = db.Column(db.Numeric(12, 2))
    salary_max = db.Column(db.Numeric(12, 2))
    salary_visible = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    application_deadline = db.Column(db.Date)
    application_instructions = db.Column(db.Text)
    status = db.Column(db.String(16), nullable=False, default="draft", server_default="draft")
    published_at = db.Column(db.DateTime(timezone=True))
    closed_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    organization = db.relationship("Organization", back_populates="jobs")
    creator = db.relationship("User")
    industry = db.relationship("Industry")
    region = db.relationship("GhanaRegion")
    district = db.relationship(
        "District",
        foreign_keys=[district_id, region_id],
        overlaps="region",
    )
    skills = db.relationship(
        "JobSkill",
        back_populates="job",
        cascade="all, delete-orphan",
    )
    required_documents = db.relationship(
        "JobRequiredDocument",
        back_populates="job",
        cascade="all, delete-orphan",
    )


class JobSkill(db.Model):
    __tablename__ = "job_skills"
    __table_args__ = (
        UniqueConstraint("job_id", "skill_id", name="uq_job_skill"),
        Index("ix_job_skills_skill_job", "skill_id", "job_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("professional_skills.id", ondelete="RESTRICT"),
        nullable=False,
    )

    job = db.relationship("Job", back_populates="skills")
    skill = db.relationship("Skill")


class JobRequiredDocument(db.Model):
    __tablename__ = "job_required_documents"
    __table_args__ = (
        UniqueConstraint("job_id", "normalized_name", name="uq_job_required_document"),
        Index("ix_job_required_documents_job", "job_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    normalized_name = db.Column(db.String(120), nullable=False)
    required = db.Column(db.Boolean, nullable=False, default=True, server_default="true")

    job = db.relationship("Job", back_populates="required_documents")


class SavedJob(db.Model):
    __tablename__ = "saved_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_saved_job_user_job"),
        Index("ix_saved_jobs_user_created", "user_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    user = db.relationship("User")
    job = db.relationship("Job")


class JobApplication(db.Model):
    __tablename__ = "job_applications"
    __table_args__ = (
        UniqueConstraint("job_id", "applicant_id", name="uq_application_job_applicant"),
        CheckConstraint(
            "status IN ('submitted', 'under_review', 'shortlisted', 'interview', "
            "'offered', 'hired', 'rejected', 'withdrawn')",
            name="ck_application_status",
        ),
        Index("ix_applications_job_status_submitted", "job_id", "status", "submitted_at"),
        Index("ix_applications_applicant_submitted", "applicant_id", "submitted_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    applicant_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    status = db.Column(
        db.String(20),
        nullable=False,
        default="submitted",
        server_default="submitted",
    )
    cover_letter = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )
    withdrawn_at = db.Column(db.DateTime(timezone=True))

    job = db.relationship("Job")
    applicant = db.relationship("User")
    documents = db.relationship(
        "ApplicationDocument",
        back_populates="application",
        cascade="all, delete-orphan",
    )
    status_history = db.relationship(
        "ApplicationStatusHistory",
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationStatusHistory.created_at",
    )
    internal_notes = db.relationship(
        "ApplicationNote",
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationNote.created_at",
    )


class ApplicationDocument(db.Model):
    __tablename__ = "application_documents"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("job_applications.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_type = db.Column(db.String(120), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    storage_key = db.Column(db.String(512), nullable=False, unique=True)
    content_type = db.Column(db.String(100), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    application = db.relationship("JobApplication", back_populates="documents")


class ApplicationStatusHistory(db.Model):
    __tablename__ = "application_status_history"
    __table_args__ = (
        Index("ix_application_status_history_application", "application_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("job_applications.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    previous_status = db.Column(db.String(20))
    new_status = db.Column(db.String(20), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    application = db.relationship("JobApplication", back_populates="status_history")
    actor = db.relationship("User")


class ApplicationNote(db.Model):
    __tablename__ = "application_notes"
    __table_args__ = (
        Index("ix_application_notes_application_created", "application_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("job_applications.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    content = db.Column(db.String(4000), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    application = db.relationship("JobApplication", back_populates="internal_notes")
    author = db.relationship("User")
