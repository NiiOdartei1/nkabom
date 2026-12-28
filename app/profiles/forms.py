from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    FileField,
    HiddenField,
    IntegerField,
    SelectField,
    SelectMultipleField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional, Regexp


class ProfileEditForm(FlaskForm):
    headline = StringField("Professional headline", validators=[Optional(), Length(max=160)])
    about = TextAreaField("About", validators=[Optional(), Length(max=5000)])
    phone_number = StringField("Phone number (private by default)", validators=[Optional(), Length(max=40)])
    country_code = StringField(
        "Country code",
        validators=[Optional(), Regexp(r"^[A-Za-z]{2}$", message="Use a two-letter country code.")],
        default="GH",
    )
    region_code = SelectField("Ghana region", choices=[], validators=[Optional()])
    district_name = StringField("District", validators=[Optional(), Length(max=120)])
    locality_name = StringField("Locality", validators=[Optional(), Length(max=120)])
    industry_name = StringField("Industry", validators=[Optional(), Length(max=100)])
    interests = StringField(
        "Professional interests (comma separated)",
        validators=[Optional(), Length(max=2100)],
    )
    availability = SelectField(
        "Availability",
        choices=[
            ("open_to_opportunities", "Open to opportunities"),
            ("available_now", "Available now"),
            ("available_with_notice", "Available with notice"),
            ("not_available", "Not available"),
        ],
    )
    employment_preferences = SelectMultipleField(
        "Employment preferences",
        choices=[
            ("full_time", "Full-time"),
            ("part_time", "Part-time"),
            ("contract", "Contract"),
            ("temporary", "Temporary"),
            ("internship", "Internship"),
            ("apprenticeship", "Apprenticeship"),
            ("graduate_trainee", "Graduate trainee"),
            ("freelance", "Freelance"),
            ("remote", "Remote"),
        ],
        validators=[Optional()],
    )
    visibility = SelectField(
        "Profile visibility",
        choices=[("public", "Public"), ("private", "Private")],
    )
    show_location = BooleanField("Show my location publicly")
    show_phone_number = BooleanField("Show my phone number publicly")
    show_skills = BooleanField("Show skills publicly", default=True)
    show_employment = BooleanField("Show employment history publicly", default=True)
    show_education = BooleanField("Show education publicly", default=True)
    show_certifications = BooleanField("Show certifications publicly", default=True)
    show_projects = BooleanField("Show projects publicly", default=True)
    profile_photo = FileField("Profile photograph")
    cover_photo = FileField("Cover photograph")
    submit = SubmitField("Save profile")


class SkillForm(FlaskForm):
    name = StringField("Skill", validators=[Length(min=1, max=100)])
    category = StringField("Category (optional)", validators=[Optional(), Length(max=100)])
    proficiency = SelectField(
        "Proficiency",
        choices=[
            ("beginner", "Beginner"),
            ("intermediate", "Intermediate"),
            ("advanced", "Advanced"),
            ("expert", "Expert"),
        ],
    )
    years_experience = IntegerField(
        "Years of experience (optional)",
        validators=[Optional(), NumberRange(min=0, max=80)],
    )
    featured = BooleanField("Feature this skill")
    submit = SubmitField("Add skill")


class EmploymentForm(FlaskForm):
    record_id = HiddenField()
    title = StringField(
        "Job title or trade",
        validators=[DataRequired(), Length(max=160)],
    )
    organization = StringField(
        "Employer or client",
        validators=[DataRequired(), Length(max=160)],
    )
    employment_type = SelectField(
        "Employment type",
        choices=[
            ("", "Select type"),
            ("full_time", "Full-time"),
            ("part_time", "Part-time"),
            ("contract", "Contract"),
            ("temporary", "Temporary"),
            ("internship", "Internship"),
            ("apprenticeship", "Apprenticeship"),
            ("graduate_trainee", "Graduate trainee"),
            ("freelance", "Freelance"),
            ("remote", "Remote"),
        ],
        validators=[Optional()],
    )
    location = StringField("Location", validators=[Optional(), Length(max=160)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=5000)])
    start_date = DateField("Start date", validators=[Optional()])
    end_date = DateField("End date", validators=[Optional()])
    currently_working = BooleanField("I currently work here")
    submit = SubmitField("Save experience")


class EducationForm(FlaskForm):
    record_id = HiddenField()
    institution = StringField(
        "School, institution, or apprenticeship",
        validators=[DataRequired(), Length(max=160)],
    )
    qualification = StringField("Qualification (optional)", validators=[Optional(), Length(max=160)])
    field_of_study = StringField("Field of study (optional)", validators=[Optional(), Length(max=160)])
    description = TextAreaField("Details", validators=[Optional(), Length(max=5000)])
    start_date = DateField("Start date", validators=[Optional()])
    end_date = DateField("End date", validators=[Optional()])
    submit = SubmitField("Save education")


class CertificationForm(FlaskForm):
    record_id = HiddenField()
    name = StringField(
        "Certification or qualification",
        validators=[DataRequired(), Length(max=160)],
    )
    issuer = StringField(
        "Issuing organization",
        validators=[DataRequired(), Length(max=160)],
    )
    issue_date = DateField("Issue date", validators=[Optional()])
    expiry_date = DateField("Expiry date", validators=[Optional()])
    credential_url = StringField("Credential link", validators=[Optional(), Length(max=500)])
    credential_id = StringField("Credential ID (optional)", validators=[Optional(), Length(max=120)])
    submit = SubmitField("Save certification")


class ProjectForm(FlaskForm):
    record_id = HiddenField()
    title = StringField(
        "Project or portfolio item",
        validators=[DataRequired(), Length(max=160)],
    )
    role = StringField("Your role (optional)", validators=[Optional(), Length(max=120)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=5000)])
    project_url = StringField("Project link", validators=[Optional(), Length(max=500)])
    start_date = DateField("Start date", validators=[Optional()])
    end_date = DateField("End date", validators=[Optional()])
    featured = BooleanField("Feature this project")
    submit = SubmitField("Save project")


class LanguageForm(FlaskForm):
    name = StringField("Language", validators=[DataRequired(), Length(max=80)])
    proficiency = SelectField(
        "Proficiency",
        choices=[
            ("", "Select proficiency"),
            ("basic", "Basic"),
            ("conversational", "Conversational"),
            ("professional", "Professional"),
            ("fluent", "Fluent"),
            ("native", "Native"),
        ],
        validators=[DataRequired()],
    )
    submit = SubmitField("Add language")
