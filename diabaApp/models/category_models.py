import secrets
import string
from django.db import models
from diabaApp import validators
from datetime import datetime

_REFCODE_ALPHABET = string.ascii_uppercase + string.digits


def generate_unique_refcode(model_cls, field_name, length=8):
    """Generate a unique uppercase alphanumeric reference code for the given model field."""
    while True:
        code = "".join(secrets.choice(_REFCODE_ALPHABET) for _ in range(length))
        if not model_cls.objects.filter(**{field_name: code}).exists():
            return code


class CategoryDetail(models.Model):
    category = models.CharField(max_length=100, verbose_name="category",  null=True)
    category_french = models.CharField(max_length=100, verbose_name="category_french",  null=True)
    category_refcode = models.CharField(max_length=16, unique=True, db_index=True, null=True, blank=True, verbose_name="category_refcode")
    image = models.FileField(upload_to='image/category', verbose_name='Image', null=True, blank=True,
                        validators=[validators.validate_file_extension_image])
    status = models.CharField(max_length=100, verbose_name="status",  null=True)

    def save(self, *args, **kwargs):
        if not self.category_refcode:
            self.category_refcode = generate_unique_refcode(CategoryDetail, "category_refcode")
        super().save(*args, **kwargs)

    def __str__(self):
        return "%s" % self.category

class SubCategoryDetail(models.Model):
    category = models.ForeignKey(CategoryDetail, null=True,verbose_name="category", on_delete=models.CASCADE)
    subcategory = models.CharField(max_length=100, verbose_name="subcategory",  null=True)
    subcategory_french = models.CharField(max_length=100, verbose_name="subcategory_french",  null=True)
    subcategory_refcode = models.CharField(max_length=16, unique=True, db_index=True, null=True, blank=True, verbose_name="subcategory_refcode")
    image = models.FileField(upload_to='image/subCategory', verbose_name='Image', null=True, blank=True,
                        validators=[validators.validate_file_extension_image])
    status = models.CharField(max_length=100, verbose_name="status",  null=True)

    def save(self, *args, **kwargs):
        if not self.subcategory_refcode:
            self.subcategory_refcode = generate_unique_refcode(SubCategoryDetail, "subcategory_refcode")
        super().save(*args, **kwargs)

    def __str__(self):
        return "%s" % self.id


class SuperSubCategoryDetail(models.Model):
    category = models.ForeignKey(CategoryDetail, null=True,verbose_name="CategoryDetail", on_delete=models.CASCADE)
    subcategory = models.ForeignKey(SubCategoryDetail, null=True,verbose_name="SubCategoryDetail", on_delete=models.CASCADE)
    super_subcategory = models.CharField(max_length=100, verbose_name="subcategory",  null=True)
    image = models.FileField(upload_to='image/superSubCategory', verbose_name='Image', null=True, blank=True,
                        validators=[validators.validate_file_extension_image])
    status = models.CharField(max_length=100, verbose_name="status",  null=True)

    def __str__(self):
        return "%s" % self.id
