"""
API v1 routers

app/api/v1/_init_.py
"""
from fastapi import APIRouter

# Create the main API router
api_router = APIRouter()

# Import individual routers
from app.api.v1.auth import router as auth_router
from app.api.v1.users import router as users_router
from app.api.v1.videos import router as videos_router
from app.api.v1.scheduled_posts import router as scheduled_posts_router
from app.api.v1.comments import router as comments_router
from app.api.v1.feed import router as feed_router
from app.api.v1.metrics import router as metrics_router
from app.api.v1.reports import router as reports_router
from app.api.v1.drafts import router as drafts_router
from app.api.v1.music import router as music_router
from app.api.v1.categories import router as categories_router
from app.api.v1.config import router as config_router
from app.api.v1.recombee import router as recombee_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.tv import router as tv_router
from app.api.v1.creators import router as creators_router
from app.api.v1.leaderboard import router as leaderboard_router
from app.api.v1.points import router as points_router
from app.api.v1.challenges import router as challenges_router
from app.api.v1.feed_cards import router as feed_cards_router
from app.api.v1.install_source import router as install_source_router
from app.api.v1.language_hop import router as language_hop_router
from app.api.v1.admin import router as admin_router
from app.api.v1.hashtags import router as hashtags_router
from app.api.v1.milestones import router as milestones_router
from app.api.v1.home_ground import router as home_ground_router
from app.api.v1.creator_push import router as creator_push_router



# Include all routers
api_router.include_router(auth_router, prefix="/auth", tags=["authentication"])
api_router.include_router(users_router, prefix="/users", tags=["users"])
# Before videos_router, so "/videos/scheduled" isn't matched by "/videos/{video_id}".
api_router.include_router(scheduled_posts_router, prefix="/videos", tags=["scheduled posts"])
from app.api.v1.feed_fx import router as feed_fx_router  # noqa: E402
api_router.include_router(feed_fx_router, prefix="/videos", tags=["feed-fx"])
from app.api.v1.profile_plus import router as profile_plus_router  # noqa: E402
api_router.include_router(profile_plus_router, prefix="/users", tags=["profile"])
api_router.include_router(videos_router, prefix="/videos", tags=["videos"])
from app.api.v1.mod import router as mod_router  # noqa: E402
api_router.include_router(mod_router, prefix="/mod", tags=["moderation"])
from app.api.v1.team import router as team_router  # noqa: E402
api_router.include_router(team_router, prefix="/team", tags=["wano-team"])
from app.api.v1.comeback import router as comeback_router  # noqa: E402
api_router.include_router(comeback_router, prefix="/comeback", tags=["comeback"])
from app.api.v1.growth import router as growth_router  # noqa: E402
api_router.include_router(growth_router, prefix="/growth", tags=["growth"])
api_router.include_router(comments_router, prefix="", tags=["comments"])
from app.api.v1.show_me import router as show_me_router  # noqa: E402
api_router.include_router(show_me_router, prefix="/show-me", tags=["show-me"])
from app.api.v1.hire import router as hire_router  # noqa: E402
api_router.include_router(hire_router, prefix="/hire", tags=["hire"])
from app.api.v1.business import router as business_router  # noqa: E402
api_router.include_router(business_router, prefix="/business", tags=["business"])
from app.api.v1.bring_in import router as bring_in_router  # noqa: E402
api_router.include_router(bring_in_router, prefix="/bring-in", tags=["bring-in"])
from app.api.v1.link_preview import router as link_preview_router  # noqa: E402
api_router.include_router(link_preview_router, prefix="/link-preview", tags=["link-preview"])
from app.api.v1.feed_tune import router as feed_tune_router  # noqa: E402
api_router.include_router(feed_tune_router, prefix="/feed-tune", tags=["feed"])
from app.api.v1.find_friends import router as find_friends_router  # noqa: E402
api_router.include_router(find_friends_router, prefix="/find-friends", tags=["find-friends"])
from app.api.v1.groups import router as groups_router  # noqa: E402
api_router.include_router(groups_router, prefix="/groups", tags=["groups"])
api_router.include_router(feed_router, prefix="/feed", tags=["feed"])
api_router.include_router(metrics_router, prefix="/metrics", tags=["metrics"])
api_router.include_router(reports_router, prefix="/reports", tags=["reports"])
api_router.include_router(drafts_router, prefix="/drafts", tags=["drafts"])
api_router.include_router(music_router, prefix="/music", tags=["music"])
api_router.include_router(categories_router, prefix="/categories", tags=["categories"])
api_router.include_router(config_router, prefix="/config", tags=["config"])
api_router.include_router(recombee_router, prefix="/recombee", tags=["recombee"])
# Before notifications_router so /notifications/system is never read as a notification id.
from app.api.v1.suggest_inbox import router as suggest_inbox_router  # noqa: E402
api_router.include_router(suggest_inbox_router, tags=["search", "notifications"])
api_router.include_router(notifications_router, prefix="/notifications", tags=["notifications"])
from app.api.v1.perf import router as perf_router  # noqa: E402
api_router.include_router(perf_router, prefix="/perf", tags=["speed"])
from app.api.v1.tv_plus import router as tv_plus_router  # noqa: E402
api_router.include_router(tv_plus_router, prefix="/tv/plus", tags=["wano-tv"])
from app.api.v1.tv_more import router as tv_more_router  # noqa: E402
api_router.include_router(tv_more_router, prefix="/tv/more", tags=["wano-tv"])
api_router.include_router(tv_router, prefix="/tv", tags=["wano-tv"])
api_router.include_router(creators_router, prefix="/creators", tags=["creators"])
api_router.include_router(leaderboard_router, prefix="/leaderboard", tags=["leaderboard"])
api_router.include_router(points_router, prefix="/points", tags=["points"])
api_router.include_router(challenges_router, prefix="/challenges", tags=["challenges"])
api_router.include_router(feed_cards_router, prefix="/feed-cards", tags=["feed-cards"])
api_router.include_router(install_source_router, prefix="/install-source", tags=["install-source"])
api_router.include_router(language_hop_router, prefix="/language-hop", tags=["language-hop"])
from app.api.v1.admin_site import router as admin_site_router  # noqa: E402
api_router.include_router(admin_site_router, prefix="/admin/site", tags=["admin"])
from app.api.v1.admin_tv import router as admin_tv_router  # noqa: E402
from app.api.v1.celebrations import admin_router as celebrations_admin_router  # noqa: E402
api_router.include_router(celebrations_admin_router, prefix="/admin/celebrations", tags=["admin"])
api_router.include_router(admin_tv_router, prefix="/admin/tv", tags=["admin"])
from app.api.v1.paid_creators import router as paid_creators_router  # noqa: E402
api_router.include_router(paid_creators_router, prefix="/admin/paid-creators", tags=["admin"])
from app.api.v1.post_writing import router as post_writing_router  # noqa: E402
api_router.include_router(post_writing_router, prefix="/admin/posts", tags=["admin"])
api_router.include_router(admin_router, prefix="/admin", tags=["admin"])
from app.api.v1.get_links import router as get_links_router  # noqa: E402
api_router.include_router(get_links_router, prefix="/get-links", tags=["growth"])
from app.api.v1.film_submissions import router as film_submissions_router  # noqa: E402
api_router.include_router(film_submissions_router, prefix="/film-submissions", tags=["tv"])
from app.api.v1.public_site import router as public_site_router  # noqa: E402
api_router.include_router(public_site_router, prefix="/public", tags=["website"])
api_router.include_router(hashtags_router, prefix="/hashtags", tags=["hashtags"])
api_router.include_router(milestones_router, prefix="/milestones", tags=["milestones"])
api_router.include_router(home_ground_router, prefix="/home-ground", tags=["home-ground"])
api_router.include_router(creator_push_router, prefix="/creator", tags=["creator"])
from app.api.v1.messages import router as messages_router  # noqa: E402
api_router.include_router(messages_router, prefix="/messages", tags=["messages"])
from app.api.v1.quick_posts import router as quick_posts_router  # noqa: E402
api_router.include_router(quick_posts_router, prefix="/quick", tags=["quick posts"])
from app.api.v1.flyers import router as flyers_router  # noqa: E402
api_router.include_router(flyers_router, prefix="/flyers", tags=["flyers"])
from app.api.v1.places import router as places_router  # noqa: E402
api_router.include_router(places_router, prefix="/places", tags=["places"])
from app.api.v1.age import router as age_router  # noqa: E402
api_router.include_router(age_router, prefix="/age", tags=["age"])
from app.api.v1.whats_new import router as whats_new_router  # noqa: E402
api_router.include_router(whats_new_router, prefix="/whats-new", tags=["whats new"])
from app.api.v1.celebrations import router as celebrations_router  # noqa: E402
api_router.include_router(celebrations_router, prefix="/celebrations", tags=["celebrations"])
from app.api.v1.client_errors import router as client_errors_router  # noqa: E402
api_router.include_router(client_errors_router, prefix="/client-errors", tags=["app health"])
