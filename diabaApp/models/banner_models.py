from django.db import models


class BannerContent(models.Model):

    BANNER_TYPE_CHOICES = (
        ("container", "Container"),
        ("inquiry", "Inquiry"),
        ("marketing_popup", "Marketing Popup"),
        ("web_banner", "Web Banner"),
    )

    LANGUAGE_CHOICES = (
        ("en", "English"),
        ("fr", "French"),
    )

    STATUS_CHOICES = (
        ("active", "Active"),
        ("inactive", "Inactive"),
    )

    BANNER_FOR_CHOICES = (
        ("app", "App"),
        ("web", "Web"),
    )

    banner_type = models.CharField(max_length=50,choices=BANNER_TYPE_CHOICES)
    language = models.CharField(max_length=10,choices=LANGUAGE_CHOICES,default="en")
    banner_for = models.CharField(max_length=10,choices=BANNER_FOR_CHOICES,default="app")
    title = models.CharField(max_length=255,blank=True,null=True)
    image = models.ImageField(upload_to="banner/",blank=True,null=True)
    redirect_data = models.JSONField(blank=True, null=True, verbose_name="Banner Redirect Data")
    status = models.CharField(max_length=20,choices=STATUS_CHOICES,default="active")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["banner_type", "language", "banner_for"],
                condition=models.Q(banner_type__in=["container", "inquiry", "marketing_popup"]),
                name="unique_banner_type_language_for"
            )
        ]

    def __str__(self):
        return f"{self.banner_type} - {self.language} ({self.banner_for})"