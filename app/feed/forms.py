from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    FileField,
    HiddenField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import Length, Optional


class PostForm(FlaskForm):
    content = TextAreaField("Post", validators=[Optional(), Length(max=5000)])
    audience = SelectField(
        "Audience",
        choices=[("public", "Public"), ("connections", "Connections")],
    )
    media = FileField("Image or video", validators=[Optional()])
    submit = SubmitField("Publish")


class CommentForm(FlaskForm):
    parent_id = HiddenField()
    content = TextAreaField("Comment", validators=[Length(min=1, max=3000)])
    submit = SubmitField("Comment")


class ReportForm(FlaskForm):
    reason = SelectField(
        "Reason",
        choices=[
            ("spam", "Spam"),
            ("harassment", "Harassment"),
            ("false_information", "False information"),
            ("inappropriate", "Inappropriate content"),
            ("impersonation", "Impersonation"),
            ("other", "Other"),
        ],
    )
    details = StringField("Additional details", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Submit report")


class DashboardPreferencesForm(FlaskForm):
    show_professionals = BooleanField("Recommended professionals")
    show_jobs = BooleanField("Recommended jobs")
    show_development = BooleanField("Professional development suggestions")
    show_networking = BooleanField("Networking opportunities")
    submit = SubmitField("Save dashboard preferences")
