"""
Search services for global search functionality.
"""

from hashlib import sha256
from urllib.parse import quote
from uuid import uuid4

from django.core.cache import cache
from django.db.models import Case, CharField, Count, F, Max, Prefetch, Value, When
from django.contrib.postgres.search import TrigramSimilarity
from django.db.models.functions import Greatest, Coalesce, Substr, Least

from core.rich_text import plain_text
from courses.models import Course, CourseReview
from courses.services.course_get_teachers import sort_teachers_by_surname
from forum.models import ForumPost, ForumPostComment
from wiki.models import WikiPage
from teachers.models import Teacher
from teachers.services.teachers_stats import TEACHER_SEARCH_VERSION_KEY
from accounts.models import Profile
from accounts.presentation import public_name
from accounts.services.public_activity import public_activity_counts
from accounts.services.privacy_service import visible_comments, visible_posts, visible_reviews

from .algorithms import (
    get_similarity_threshold,
    create_popularity_norm,
    create_final_score_expr,
    create_snippet_expr,
    apply_short_query_filters,
)
from .utils import (
    build_search_result,
    validate_and_sanitize_search_query,
)

# Result limits
MAX_RESULTS_PER_TYPE = 60    # Maximum results per content type


def _byline():
    """Exclude anonymous names from both the trigram score and substring filter."""
    return Case(
        When(is_anonymous=False, then=F("author__profile__nickname")),
        default=Value(""),
        output_field=CharField(),
    )


def search_courses(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in Course model using trigram similarity.

    Searches across: subject_code, title, department
    Snippet: ai_summary or title
    Popularity: based on review count
    """
    courses_qs = Course.objects.annotate(
        similarity=Greatest(
            Coalesce(TrigramSimilarity('subject_code', query), Value(0.0)),
            Coalesce(TrigramSimilarity('title', query), Value(0.0)),
            Coalesce(TrigramSimilarity('department', query), Value(0.0))
        ),
        snippet=create_snippet_expr('ai_summary', 'title'),
        popularity_norm=create_popularity_norm('rating_reviews_count', 'reviews'),
    ).annotate(
        final_score=create_final_score_expr()
    )

    # Apply filters
    if is_short_query:
        courses_qs = apply_short_query_filters(
            courses_qs, query, similarity_threshold,
            text_fields=['subject_code', 'title', 'department']
        )
    else:
        courses_qs = courses_qs.filter(similarity__gte=similarity_threshold)

    # Optimize field loading and ordering
    courses = courses_qs.only(
        'course_id', 'subject_code', 'title', 'ai_summary', 'department',
        'rating_score', 'last_updated', 'rating_reviews_count'
    ).prefetch_related(
        Prefetch('teachers', queryset=Teacher.objects.only('id', 'name'))
    ).order_by('-final_score', '-last_updated', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for course in courses:
        snippet = course.snippet or ''

        teacher_names = ', '.join(
            (t.name or '')
            for t in sort_teachers_by_surname(course.teachers.all())
            if (t.name or '').strip()
        ).strip()

        metadata = {
            'subject_code': course.subject_code,
            'department': course.department,
            'rating': course.rating_score,
            'created_at': course.last_updated.isoformat(),
        }
        if teacher_names:
            metadata['teacher_names'] = teacher_names

        results.append({
            **build_search_result(
                'course', course.course_id, f"{course.subject_code} {course.title}",
                snippet, f"/courses/{course.course_id}",
                metadata
            ),
            'score': float(course.final_score)
        })
    return results


def search_forum_posts(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in ForumPost model using trigram similarity.

    Searches across: title, content, author nickname
    Weighted: title (60%), content (35%), author (5%)
    Snippet: post content
    Popularity: based on likes count
    """
    from .algorithms import FORUM_POST_WEIGHTS

    posts_qs = ForumPost.objects.filter(visible_posts()).annotate(search_author=_byline()).alias(
        title_sim=Coalesce(TrigramSimilarity('title', query), Value(0.0)),
        content_sim=Coalesce(TrigramSimilarity('content', query), Value(0.0)),
        author_sim=Coalesce(TrigramSimilarity("search_author", query), Value(0.0)),
    ).annotate(
        snippet=Coalesce(Substr('content', 1, 200), Value('')),
    ).annotate(
        similarity=(
            F('title_sim') * Value(FORUM_POST_WEIGHTS['title']) +
            F('content_sim') * Value(FORUM_POST_WEIGHTS['content']) +
            F('author_sim') * Value(FORUM_POST_WEIGHTS['author'])
        ),
        popularity_norm=create_popularity_norm('likes_count', 'likes'),
        final_score=create_final_score_expr()
    )

    if is_short_query:
        posts_qs = apply_short_query_filters(
            posts_qs, query, similarity_threshold,
            text_fields=['title', 'content', 'search_author']
        )
    else:
        posts_qs = posts_qs.filter(similarity__gte=similarity_threshold)

    posts = posts_qs.only("id", "title", "created_at", "likes_count", "is_anonymous").order_by('-final_score', '-created_at', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for post in posts:
        snippet = post.snippet or ''
        metadata = {
            'author': (post.search_author or '?') if not post.is_anonymous else 'Anonymous',
            'created_at': post.created_at.isoformat(),
            'likes_count': post.likes_count
        }
        results.append({
            **build_search_result(
                'forum_post', post.id, post.title, snippet, f"/post/{post.id}", metadata
            ),
            'score': float(post.final_score)
        })
    return results


def search_forum_comments(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in ForumPostComment model using trigram similarity.

    Searches across: content, author nickname
    Snippet: comment content
    Popularity: based on likes count
    """
    comments_qs = ForumPostComment.objects.filter(
        visible_comments(), visible_posts(prefix="post__"), is_deleted=False
    ).annotate(search_author=_byline()).alias(
        content_sim=Coalesce(TrigramSimilarity('content', query), Value(0.0)),
        author_sim=Coalesce(TrigramSimilarity("search_author", query), Value(0.0)),
    ).annotate(
        snippet=create_snippet_expr('content'),
    ).annotate(
        similarity=Greatest(F('content_sim'), F('author_sim')),
        popularity_norm=create_popularity_norm('likes_count', 'likes'),
        final_score=create_final_score_expr()
    )

    if is_short_query:
        comments_qs = apply_short_query_filters(
            comments_qs, query, similarity_threshold,
            text_fields=['content', 'search_author', 'post__title']
        )
    else:
        comments_qs = comments_qs.filter(similarity__gte=similarity_threshold)

    comments = comments_qs.select_related("post").only("id", "post__title", "created_at", "is_anonymous").order_by('-final_score', '-created_at', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for comment in comments:
        snippet = comment.snippet or ''
        metadata = {
            'parent_id': str(comment.post.id),
            'parent_title': comment.post.title,
            'author': (comment.search_author or '?') if not comment.is_anonymous else 'Anonymous',
            'created_at': comment.created_at.isoformat(),
            'title_template': 'commentOn',
        }
        results.append({
            **build_search_result(
                'forum_comment', comment.id, comment.post.title, snippet,
                f"/post/{comment.post.id}#comment-{comment.id}", metadata
            ),
            'score': float(comment.final_score)
        })
    return results


def search_course_reviews(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in CourseReview model using trigram similarity.

    Searches across: content, author nickname
    Snippet: review content
    Popularity: based on likes count
    """
    reviews_qs = CourseReview.objects.filter(visible_reviews()).annotate(search_author=_byline()).alias(
        content_sim=Coalesce(TrigramSimilarity('content', query), Value(0.0)),
        author_sim=Coalesce(TrigramSimilarity("search_author", query), Value(0.0)),
    ).annotate(
        snippet=create_snippet_expr('content'),
    ).annotate(
        similarity=Greatest(F('content_sim'), F('author_sim')),
        popularity_norm=create_popularity_norm('likes_count', 'likes'),
        final_score=create_final_score_expr()
    )

    if is_short_query:
        reviews_qs = apply_short_query_filters(
            reviews_qs, query, similarity_threshold,
            text_fields=['content', 'search_author']
        )
    else:
        reviews_qs = reviews_qs.filter(similarity__gte=similarity_threshold)

    reviews = reviews_qs.select_related("course").only(
        "id", "course__title", "course__subject_code", "created_at", "is_anonymous", "overall_rating"
    ).order_by('-final_score', '-created_at', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for review in reviews:
        content_snippet = review.snippet or ''
        course_title = f"{review.course.subject_code} {review.course.title}"

        results.append({
            **build_search_result(
                'course_review', review.id, course_title, content_snippet,
                f"/courses/{review.course.course_id}#review-{review.id}",
                {
                    'parent_id': str(review.course.course_id),
                    'parent_title': course_title,
                    'author': (review.search_author or '?') if not review.is_anonymous else 'Anonymous',
                    'created_at': review.created_at.isoformat(),
                    'rating': review.overall_rating,
                    'title_template': 'reviewOn',
                }
            ),
            'score': float(review.final_score)
        })
    return results


def search_wiki_pages(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in WikiPage model using trigram similarity.

    Searches across: title, content, summary, tags, author nickname
    Snippet: summary or content
    Popularity: based on view count
    Only returns published pages
    """
    wiki_qs = WikiPage.objects.annotate(
        similarity=Greatest(
            Coalesce(TrigramSimilarity('title', query), Value(0.0)),
            Coalesce(TrigramSimilarity('content', query), Value(0.0)),
            Coalesce(TrigramSimilarity('summary', query), Value(0.0)),
            Coalesce(TrigramSimilarity('tags', query), Value(0.0)),
            Coalesce(TrigramSimilarity('author__profile__nickname', query), Value(0.0))
        ),
        snippet=create_snippet_expr('summary', 'content'),
    ).annotate(
        popularity_norm=create_popularity_norm('view_count', 'views'),
        final_score=create_final_score_expr()
    ).filter(status='published')

    if is_short_query:
        wiki_qs = apply_short_query_filters(
            wiki_qs, query, similarity_threshold,
            text_fields=['title', 'content', 'summary', 'tags', 'author__profile__nickname']
        )
    else:
        wiki_qs = wiki_qs.filter(similarity__gte=similarity_threshold)

    wiki_pages = wiki_qs.select_related('author', 'author__profile').defer(
        'content'
    ).order_by('-final_score', '-updated_at', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for wiki_page in wiki_pages:
        snippet = wiki_page.snippet or ''

        results.append({
            **build_search_result(
                'wiki', wiki_page.id, wiki_page.title, snippet,
                f"/wiki/{quote(wiki_page.slug, safe='')}?language={wiki_page.language}",
                {
                    'author': public_name(wiki_page.author),
                    'created_at': wiki_page.created_at.isoformat(),
                    'updated_at': wiki_page.updated_at.isoformat(),
                    'view_count': wiki_page.view_count
                }
            ),
            'score': float(wiki_page.final_score)
        })
    return results


def search_teachers(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in Teacher model using trigram similarity.

    Searches across: name, department, biography, research_interests,
    academic_and_professional_experience, professional_qualifications
    Snippet: biography (fallback to research_interests) or title-department combination
    Popularity: based on review count
    """
    teachers_qs = Teacher.objects.annotate(
        similarity=Greatest(
            Coalesce(TrigramSimilarity('name', query), Value(0.0)),
            Coalesce(TrigramSimilarity('department', query), Value(0.0)),
            Coalesce(TrigramSimilarity('biography', query), Value(0.0)),
            Coalesce(TrigramSimilarity('research_interests', query), Value(0.0)),
            Coalesce(TrigramSimilarity('academic_and_professional_experience', query), Value(0.0)),
            Coalesce(TrigramSimilarity('professional_qualifications', query), Value(0.0)),
        ),
        snippet=create_snippet_expr('biography', 'research_interests'),
    ).annotate(
        popularity_norm=create_popularity_norm('rating_reviews_count', 'reviews'),
        final_score=create_final_score_expr()
    )

    if is_short_query:
        teachers_qs = apply_short_query_filters(
            teachers_qs, query, similarity_threshold,
            text_fields=['name', 'department', 'biography', 'research_interests', 'academic_and_professional_experience', 'professional_qualifications']
        )
    else:
        teachers_qs = teachers_qs.filter(similarity__gte=similarity_threshold)

    teachers = teachers_qs.only(
        'id', 'name', 'title', 'department', 'rating_overall', 'rating_reviews_count'
    ).order_by('-final_score', '-updated_at', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for teacher in teachers:
        snippet = teacher.snippet or (
            f"{teacher.title} - {teacher.department}" if teacher.title or teacher.department else ''
        )

        results.append({
            **build_search_result(
                'teacher', teacher.id, teacher.name, snippet, f"/teachers/{teacher.id}",
                {
                    'title': teacher.title,
                    'department': teacher.department,
                    'rating': teacher.rating_overall,
                    'reviews_count': teacher.rating_reviews_count
                }
            ),
            'score': float(teacher.final_score)
        })
    return results


def search_users(query: str, similarity_threshold: float, is_short_query: bool) -> list:
    """
    Search in User/Profile model using trigram similarity.

    Searches across: nickname
    Snippet: user pronouns
    Popularity: based on combined posts and reviews count
    """
    profiles_qs = Profile.objects.annotate(
        similarity=Coalesce(TrigramSimilarity('nickname', query), Value(0.0))
    )

    if is_short_query:
        profiles_qs = apply_short_query_filters(
            profiles_qs, query, similarity_threshold,
            text_fields=['nickname']
        )
    else:
        profiles_qs = profiles_qs.filter(similarity__gte=similarity_threshold)

    # Neither the ranking nor the metadata may disclose anonymous activity.
    profiles = profiles_qs.annotate(
        **public_activity_counts("user_id", include_comments=False),
        activity_score=F('public_posts') + F('public_reviews'),
        popularity_norm=Least(F('activity_score') / Value(100.0), Value(1.0)),
        final_score=create_final_score_expr()
    ).order_by('-final_score', 'pk')[:MAX_RESULTS_PER_TYPE]

    results = []
    for profile in profiles:

        # Build snippet with pronouns if available
        snippet_parts = []
        pronouns = profile.pronouns.strip() if profile.pronouns else None
        if pronouns:
            snippet_parts.append(pronouns)

        results.append({
            **build_search_result(
                'user', profile.user_id, profile.nickname,
                ' | '.join(snippet_parts) if snippet_parts else '',
                f"/user/{profile.user_id}",
                {
                    'nickname': profile.nickname,
                    'avatar_url': profile.avatar_url,
                    'forum_posts_count': profile.public_posts,
                    'course_reviews_count': profile.public_reviews,
                    'pronouns': pronouns
                }
            ),
            'score': float(profile.final_score)
        })
    return results


def _teacher_results(query, threshold, short):
    # Only this public, read-mostly directory is cached. A sync changes updated_at.
    version = Teacher.objects.aggregate(latest=Max("updated_at"), count=Count("pk"))
    generation = cache.get_or_set(TEACHER_SEARCH_VERSION_KEY, uuid4, timeout=300)
    key = sha256(f"{query}|{version['latest']}|{version['count']}|{generation}".encode()).hexdigest()
    return cache.get_or_set(
        f"search:teachers:v1:{key}", lambda: search_teachers(query, threshold, short), timeout=60
    )


SEARCH_TYPES = {
    "course": search_courses,
    "forum_post": search_forum_posts,
    "forum_comment": search_forum_comments,
    "course_review": search_course_reviews,
    "wiki": search_wiki_pages,
    "teacher": _teacher_results,
    "user": search_users,
}


def perform_global_search(query: str, filter_types: set, page: int = 1, page_size: int = 20) -> dict:
    """
    Perform global search across multiple content types.

    Args:
        query: Search query string
        filter_types: Set of content types to search (e.g., {'course', 'forum_post'})
        page: Page number (1-based)
        page_size: Results per page

    Returns:
        Dictionary with search results and pagination info
    """
    # Validate and sanitize search query
    sanitized_query = validate_and_sanitize_search_query(query)

    # Get similarity threshold based on query length
    similarity_threshold, is_short_query = get_similarity_threshold(len(sanitized_query))

    results = []
    for kind, search in SEARCH_TYPES.items():
        if kind in filter_types:
            results.extend(search(sanitized_query, similarity_threshold, is_short_query))

    results.sort(key=lambda item: item["score"], reverse=True)
    total = len(results)
    start = (page - 1) * page_size
    end = start + page_size
    paginated_results = []
    for result in results[start:end]:
        item = result.copy()
        del item["score"]
        if item["type"] in {"forum_post", "forum_comment", "course_review"}:
            item["snippet"] = plain_text(item["snippet"])
        paginated_results.append(item)

    return {
        "results": paginated_results,
        "total": total,
        "page": page,
        "page_size": page_size
    }

