"""
Wiki application views.

Provides ViewSets for WikiCategory and WikiPage models with appropriate permissions.
"""

from rest_framework import viewsets, serializers
from rest_framework.decorators import action
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response
from django.db.models import Case, Count, Q, When
from django.conf import settings
from django.http import Http404
from .models import WikiPage, WikiCategory
from .serializers import (
    WikiPageListSerializer,
    WikiPageDetailSerializer,
    WikiPageCreateUpdateSerializer,
    WikiCategorySerializer,
)
from .permissions import WikiPermissions, can_view_drafts


class LocalizedWikiViewSet(viewsets.ModelViewSet):
    permission_classes = [WikiPermissions]
    lookup_field = "slug"

    def get_object(self):
        # A default translation is useful for reading, but never selects a write target.
        if self.request.method not in SAFE_METHODS:
            try:
                return super().get_object()
            except self.queryset.model.MultipleObjectsReturned:
                raise serializers.ValidationError({"language": "Specify the target language in the URL."}) from None

        matches = self.filter_queryset(self.get_queryset()).filter(slug=self.kwargs["slug"])
        if not self.request.query_params.get("language"):
            preferred = Case(When(language=settings.DEFAULT_CONTENT_LANGUAGE, then=0), default=1)
            matches = matches.order_by(preferred, "id")
        obj = matches.first()
        if obj is None:
            raise Http404
        self.check_object_permissions(self.request, obj)
        return obj


class WikiCategoryViewSet(LocalizedWikiViewSet):
    queryset = WikiCategory.objects.all()
    serializer_class = WikiCategorySerializer
    
    def get_serializer_context(self):
        """Provide translations_by_group to help serializer avoid N+1 for translations."""
        ctx = super().get_serializer_context()
        groups = self.get_queryset().values("translation_group")
        items = WikiCategory.objects.filter(translation_group__in=groups).values(
            "translation_group", "id", "language", "slug"
        )
        mapping = {}
        for item in items:
            mapping.setdefault(item.pop("translation_group"), []).append(item)
        ctx["translations_by_group"] = mapping
        return ctx

    def get_queryset(self):
        """
        获取查询集 / Get queryset
        
        Optionally filters by search query and language.
        """
        queryset = (
            super()
            .get_queryset()
            .annotate(
                page_count=Count('pages', filter=Q(pages__status='published'))
            )
        )
        
        # 语言过滤 / Language filter
        language = self.request.query_params.get('language', None)
        if language:
            queryset = queryset.filter(language=language)
        
        # 搜索功能 / Search functionality
        search = self.request.query_params.get('search', None)
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(description__icontains=search)
            )
        
        return queryset


class WikiPageViewSet(LocalizedWikiViewSet):
    queryset = WikiPage.objects.select_related("author__profile", "category")

    def get_serializer_class(self):
        """
        根据动作选择序列化器 / Choose serializer based on action
        
        - list: WikiPageListSerializer (without content)
        - retrieve: WikiPageDetailSerializer (with content)
        - create/update: WikiPageCreateUpdateSerializer
        """
        if self.action in {"list", "drafts"}:
            return WikiPageListSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return WikiPageCreateUpdateSerializer
        return WikiPageDetailSerializer
    
    def get_queryset(self):
        """
        获取查询集 / Get queryset
        
        Non-staff users can only see published pages.
        Supports filtering by search, category, status, tags, language, and translation group.
        """
        queryset = super().get_queryset()
        if self.action in ('list', 'drafts'):
            queryset = queryset.defer('content')
        
        # 普通用户只能看到已发布的页面
        show_drafts = can_view_drafts(self.request.user)
        if not show_drafts:
            queryset = queryset.filter(status='published')
        
        # 语言过滤 / Language filter
        language = self.request.query_params.get('language', None)
        if language:
            queryset = queryset.filter(language=language)
        
        # 翻译组过滤 / Translation group filter
        translation_group = self.request.query_params.get('translation_group', None)
        if translation_group:
            queryset = queryset.filter(translation_group=serializers.UUIDField().run_validation(translation_group))
        
        # 搜索功能 / Search functionality
        search = self.request.query_params.get('search', None)
        if search:
            queryset = queryset.filter(
                Q(title__icontains=search) |
                Q(content__icontains=search) |
                Q(summary__icontains=search)
            )
        
        # 分类过滤 / Category filter
        category = self.request.query_params.get('category', None)
        if category:
            queryset = queryset.filter(category__slug=category)
        
        # 状态过滤（仅管理员）/ Status filter (admin only)
        if show_drafts:
            status_filter = self.request.query_params.get('status', None)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
        
        # 标签过滤 / Tags filter
        tags = self.request.query_params.get('tags', None)
        if tags:
            # Split comma-separated tags and filter
            tag_list = [tag.strip() for tag in tags.split(',') if tag.strip()]
            for tag in tag_list:
                queryset = queryset.filter(tags__icontains=tag)
        
        return queryset
    
    def retrieve(self, request, *args, **kwargs):
        """
        获取单个页面 / Retrieve a single page
        
        Increments view count when page is retrieved.
        """
        instance = self.get_object()
        
        # 增加浏览量（仅非管理员访问时）
        # Increment view count (only for non-staff access)
        if not request.user.is_staff:
            instance.increment_view_count()
        
        serializer = self.get_serializer(instance)
        return Response(serializer.data)
    
    def perform_create(self, serializer):
        """
        创建新页面 / Create new page
        
        Automatically sets the author to the current user.
        """
        serializer.save(author=self.request.user)

    @action(detail=False, methods=["get"])
    def drafts(self, request):
        drafts = self.get_queryset().filter(status="draft")
        page = self.paginate_queryset(drafts)
        data = self.get_serializer(page if page is not None else drafts, many=True).data
        return self.get_paginated_response(data) if page is not None else Response(data)

    def _set_status(self, status):
        page = self.get_object()
        page.status = status
        page.save(update_fields=["status", "updated_at"])
        return Response(self.get_serializer(page).data)

    @action(detail=True, methods=["post"])
    def publish(self, request, slug=None):
        return self._set_status("published")

    @action(detail=True, methods=["post"])
    def unpublish(self, request, slug=None):
        return self._set_status("draft")
