from flask import current_app, jsonify, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from app.network.services import network_relationship_summaries, user_summary
from app.search import search_bp
from app.search.services import (
    GLOBAL_FILTERS,
    SEARCH_CATEGORIES,
    SearchError,
    normalize_search_category,
    search_all,
    search_people,
    search_suggestions,
)
from app.recommendations.network_services import recommend_network
from app.extensions import db


FILTERS = ("q", "name", "headline", "skill", "industry", "location", "region", "district", "locality")


def _filters():
    return {key: request.args.get(key, "").strip() for key in FILTERS}


def _pagination():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return page, per_page


def _person_card(profile, relationship, viewer_id):
    user = profile.user
    current_employment = None
    if profile.visibility == "public" and profile.show_employment:
        current_employment = next(
            (item for item in profile.employment_history if item.currently_working),
            None,
        )
    location = None
    if profile.visibility == "public" and profile.show_location:
        location = (
            profile.locality.name
            if profile.locality
            else profile.district.name
            if profile.district
            else profile.region.name
            if profile.region
            else profile.country_code
        )
    person = {
        "id": user.id,
        "full_name": user.full_name,
        "headline": profile.headline if profile.visibility == "public" else None,
        "summary": profile.about if profile.visibility == "public" else None,
        "current_job_title": (
            current_employment.title if current_employment else None
        ),
        "current_organization": (
            current_employment.organization if current_employment else None
        ),
        "location": location,
        "profile_url": url_for("profiles.public_profile", user_id=user.id),
    }
    person["profile_photo_url"] = (
        url_for(
            "profiles.profile_media",
            user_id=user.id,
            slot="profile",
            filename=profile.profile_photo_key.rsplit("/", 1)[-1],
        )
        if profile.profile_photo_key
        else None
    )
    person["skills"] = (
        [item.skill.name for item in profile.skills]
        if profile.show_skills
        else []
    )
    person.update(relationship)
    person.update(
        can_follow=viewer_id is not None,
        can_connect=(
            viewer_id is not None
            and not relationship["is_connected"]
            and not relationship["request_pending"]
        ),
        can_message=viewer_id is not None,
    )
    return person


def _pagination_url(page, per_page, filters):
    active_filters = {key: value for key, value in filters.items() if value}
    return url_for(
        "search.people",
        page=page,
        per_page=per_page,
        **active_filters,
    )


@search_bp.get("/search/people")
def people():
    pagination = _pagination()
    if pagination is None or pagination[0] < 1 or pagination[1] < 1:
        return render_template(
            "network/people.html",
            results=None,
            filters=_filters(),
            error="Page and page size must be positive numbers.",
        ), 400
    filters = _filters()
    try:
        results = search_people(
            filters,
            viewer=current_user,
            page=pagination[0],
            per_page=pagination[1],
        )
    except SearchError as error:
        return render_template(
            "network/people.html",
            results=None,
            filters=filters,
            error=str(error),
        ), error.status_code
    viewer_id = current_user.id if current_user.is_authenticated else None
    relationships = network_relationship_summaries(
        viewer_id,
        [profile.user_id for profile in results.items],
    )
    network_recommendations = []
    if current_user.is_authenticated:
        network_recommendations = recommend_network(
            current_user.id,
            page=1,
            per_page=6,
        ).items
        if network_recommendations:
            recommendation_relationships = network_relationship_summaries(
                viewer_id,
                [person["id"] for person in network_recommendations],
            )
            for person in network_recommendations:
                person.update(recommendation_relationships[person["id"]])
                person.update(
                    can_follow=True,
                    can_connect=(
                        not recommendation_relationships[person["id"]]["is_connected"]
                        and not recommendation_relationships[person["id"]]["request_pending"]
                    ),
                )
    page_urls = {
        "previous": (
            _pagination_url(results.prev_num, results.per_page, filters)
            if results.has_prev
            else None
        ),
        "next": (
            _pagination_url(results.next_num, results.per_page, filters)
            if results.has_next
            else None
        ),
    }
    return render_template(
        "network/people.html",
        results=results,
        people=[
            _person_card(profile, relationships[profile.user_id], viewer_id)
            for profile in results.items
        ],
        filters=filters,
        has_filters=any(filters.values()),
        network_recommendations=network_recommendations,
        page_urls=page_urls,
        error=None,
    )


@search_bp.get("/api/v1/search/people")
def api_people():
    pagination = _pagination()
    if pagination is None or pagination[0] < 1 or pagination[1] < 1:
        return jsonify(
            error={"code": "INVALID_PAGINATION", "message": "Page and page size must be positive."}
        ), 400
    try:
        results = search_people(
            _filters(),
            viewer=current_user,
            page=pagination[0],
            per_page=pagination[1],
        )
    except SearchError as error:
        return jsonify(error={"code": error.code, "message": str(error)}), error.status_code
    return jsonify(
        people=[user_summary(profile.user) for profile in results.items],
        pagination={
            "page": results.page,
            "per_page": results.per_page,
            "pages": results.pages,
            "total": results.total,
            "has_next": results.has_next,
            "has_prev": results.has_prev,
        },
    )


def _global_filters():
    return {
        key: request.args.get(key, "").strip()
        for key in GLOBAL_FILTERS
    }


def _page_data(page):
    if page is None:
        return None
    return {
        "page": page.page,
        "per_page": page.per_page,
        "pages": page.pages,
        "total": page.total,
        "has_next": page.has_next,
        "has_prev": page.has_prev,
    }


def _global_person_cards(profiles, viewer_id):
    relationships = network_relationship_summaries(
        viewer_id,
        [profile.user_id for profile in profiles],
    )
    return [
        _person_card(profile, relationships[profile.user_id], viewer_id)
        for profile in profiles
    ]


def _global_job_card(job):
    location_parts = [
        job.location,
        job.district.name if job.district else None,
        job.region.name if job.region else None,
    ]
    if not any(location_parts):
        location_parts = [
            job.organization.locality.name if job.organization.locality else None,
            job.organization.district.name if job.organization.district else None,
            job.organization.region.name if job.organization.region else None,
        ]
    return {
        "id": job.id,
        "title": job.title,
        "description": job.description,
        "organization": {
            "name": job.organization.name,
            "slug": job.organization.slug,
            "url": url_for(
                "companies.organization_profile",
                slug=job.organization.slug,
            ),
            "logo_url": (
                url_for(
                    "companies.public_organization_media",
                    slug=job.organization.slug,
                    slot="logo",
                )
                if job.organization.logo_key
                else None
            ),
        },
        "location": ", ".join(part for part in location_parts if part) or None,
        "employment_type": job.employment_type,
        "work_arrangement": job.work_arrangement,
        "min_experience_years": job.min_experience_years,
        "max_experience_years": job.max_experience_years,
        "experience_description": job.experience_description,
        "industry": job.industry.name if job.industry else None,
        "skills": [association.skill.name for association in job.skills],
        "url": url_for("jobs.detail", job_id=job.id),
        "apply_url": url_for("jobs.apply", job_id=job.id),
    }


def _global_organization_card(organization):
    location_parts = [
        organization.locality.name if organization.locality else None,
        organization.district.name if organization.district else None,
        organization.region.name if organization.region else None,
    ]
    return {
        "id": organization.id,
        "name": organization.name,
        "slug": organization.slug,
        "description": organization.description,
        "industry": organization.industry.name if organization.industry else None,
        "organization_type": organization.organization_type,
        "location": ", ".join(part for part in location_parts if part) or None,
        "logo_url": (
            url_for(
                "companies.public_organization_media",
                slug=organization.slug,
                slot="logo",
            )
            if organization.logo_key
            else None
        ),
        "url": url_for(
            "companies.organization_profile",
            slug=organization.slug,
        ),
    }


def _serialize_global_results(results, viewer_id):
    serialized = {
        "people": {"items": [], "pagination": _page_data(results["people"])},
        "jobs": {"items": [], "pagination": _page_data(results["jobs"])},
        "companies": {"items": [], "pagination": _page_data(results["companies"])},
        "posts": {"items": [], "pagination": _page_data(results["posts"])},
        "skills": results["skills"],
    }
    if results["people"] is not None:
        serialized["people"]["items"] = _global_person_cards(
            results["people"].items,
            viewer_id,
        )
    if results["jobs"] is not None:
        serialized["jobs"]["items"] = [
            _global_job_card(job)
            for job in results["jobs"].items
        ]
    if results["companies"] is not None:
        serialized["companies"]["items"] = [
            _global_organization_card(organization)
            for organization in results["companies"].items
        ]
    if results["posts"] is not None:
        serialized["posts"]["items"] = results["posts"].items
    return serialized


def _execute_global_search(query, category, filters, page, per_page):
    return search_all(
        query,
        category=category,
        filters=filters,
        viewer=current_user,
        page=page,
        per_page=per_page,
    )


@search_bp.get("/search")
def results():
    query = " ".join(request.args.get("q", "").split())
    category = normalize_search_category(
        request.args.get("category", "all").strip().casefold()
    )
    filters = _global_filters()
    active_filters = {key: value for key, value in filters.items() if value}
    try:
        page = int(request.args.get("page", "1"))
        default_per_page = 5 if category == "all" else 20
        per_page = int(request.args.get("per_page", str(default_per_page)))
    except (TypeError, ValueError):
        return render_template(
            "search/results.html",
            query=query,
            category=category,
            filters=filters,
            results=None,
            error="Page and page size must be positive numbers.",
        ), 400
    if page < 1 or per_page < 1:
        return render_template(
            "search/results.html",
            query=query,
            category=category,
            filters=filters,
            results=None,
            error="Page and page size must be positive numbers.",
        ), 400

    category_urls = {
        key: url_for(
            "search.results",
            q=query,
            category=key,
            **active_filters,
        )
        for key in ("all", "people", "posts", "jobs", "organizations")
    }
    category_urls["companies"] = category_urls["organizations"]
    results = None
    error = None
    status_code = 200
    page_urls = {}
    if category not in SEARCH_CATEGORIES:
        error = "Select a supported search category."
        status_code = 400
    if query or any(filters.values()):
        try:
            if error:
                raise SearchError("INVALID_CATEGORY", error)
            raw_results = _execute_global_search(
                query,
                category,
                filters,
                page,
                per_page,
            )
            viewer_id = current_user.id if current_user.is_authenticated else None
            results = _serialize_global_results(raw_results, viewer_id)
        except SearchError as search_error:
            error = str(search_error)
            status_code = search_error.status_code
        except SQLAlchemyError as search_error:
            db.session.rollback()
            current_app.logger.error(
                "Global search database failure (%s)",
                type(search_error).__name__,
            )
            error = "Search is temporarily unavailable. Please try again."
            status_code = 503
    if results is not None and category != "all":
        selected_pagination = results[category]["pagination"]
        if selected_pagination:
            for direction, target_page in (
                ("previous", selected_pagination["page"] - 1),
                ("next", selected_pagination["page"] + 1),
            ):
                allowed = (
                    selected_pagination["has_prev"]
                    if direction == "previous"
                    else selected_pagination["has_next"]
                )
                page_urls[direction] = (
                    url_for(
                        "search.results",
                        q=query,
                        category=category,
                        page=target_page,
                        per_page=selected_pagination["per_page"],
                        **active_filters,
                    )
                    if allowed
                    else None
                )

    pagination = {}
    if results is not None:
        pagination = {
            key: value["pagination"]
            for key, value in results.items()
            if key != "skills"
        }
    return render_template(
        "search/results.html",
        query=query,
        category=category,
        categories=SEARCH_CATEGORIES,
        filters=filters,
        results=results,
        pagination=pagination,
        category_urls=category_urls,
        page_urls=page_urls,
        page_size=per_page,
        clear_filter_url=url_for(
            "search.results",
            q=query or None,
            category=category,
        ),
        error=error,
    ), status_code


@search_bp.get("/api/v1/search/suggestions")
def api_suggestions():
    query = " ".join(request.args.get("q", "").split())
    try:
        suggestions = search_suggestions(query, viewer=current_user)
        serialized = []
        for category, entries in suggestions.items():
            for entry in entries:
                if category == "people":
                    href = url_for("profiles.public_profile", user_id=entry["id"])
                    kind = "person"
                elif category == "jobs":
                    href = url_for("jobs.detail", job_id=entry["id"])
                    kind = "job"
                elif category == "companies":
                    href = url_for(
                        "companies.organization_profile",
                        slug=entry["slug"],
                    )
                    kind = "company"
                else:
                    href = url_for(
                        "search.results",
                        q=query,
                        category="people",
                        skill=entry["name"],
                    )
                    kind = "skill"
                serialized.append(
                    {
                        "type": kind,
                        "title": entry["title"] if "title" in entry else entry["name"],
                        "subtitle": entry.get("subtitle"),
                        "url": href,
                    }
                )
        return jsonify(query=query, suggestions=serialized)
    except SearchError as error:
        return jsonify(error={"code": error.code, "message": str(error)}), error.status_code
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Search suggestions database failure (%s)",
            type(error).__name__,
        )
        return jsonify(
            error={
                "code": "SEARCH_UNAVAILABLE",
                "message": "Search suggestions are temporarily unavailable.",
            }
        ), 503


@search_bp.get("/api/v1/search")
def api_global_search():
    query = " ".join(request.args.get("q", "").split())
    category = normalize_search_category(
        request.args.get("category", "all").strip().casefold()
    )
    filters = _global_filters()
    pagination = _pagination()
    if pagination is None or pagination[0] < 1 or pagination[1] < 1:
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page and page size must be positive.",
            }
        ), 400
    try:
        raw_results = _execute_global_search(
            query,
            category,
            filters,
            pagination[0],
            pagination[1],
        )
        viewer_id = current_user.id if current_user.is_authenticated else None
        serialized = _serialize_global_results(raw_results, viewer_id)
        return jsonify(
            query=query,
            category=category,
            results=serialized,
            pagination={
                key: value["pagination"]
                for key, value in serialized.items()
                if key != "skills"
            },
        )
    except SearchError as error:
        return jsonify(error={"code": error.code, "message": str(error)}), error.status_code
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Global search database failure (%s)",
            type(error).__name__,
        )
        return jsonify(
            error={
                "code": "SEARCH_UNAVAILABLE",
                "message": "Search is temporarily unavailable.",
            }
        ), 503
