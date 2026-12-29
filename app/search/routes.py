from flask import jsonify, render_template, request, url_for
from flask_login import current_user

from app.network.services import network_relationship_summaries, user_summary
from app.search import search_bp
from app.search.services import SearchError, search_people
from app.recommendations.network_services import recommend_network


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
    person = user_summary(user)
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
