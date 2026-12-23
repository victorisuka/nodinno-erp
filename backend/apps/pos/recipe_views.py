"""Recettes, coût matière et marge : /api/v1/pos/recipes (EF-POS-06, EF-INV-12)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import MenuItem, Option
from .services import recipes
from .views import PosView, headers, valid


class RecipeLineSerializer(serializers.Serializer):
    stock_item_id = serializers.UUIDField()
    # Vides pour un retrait : tout l'ingrédient s'enlève.
    quantity = serializers.DecimalField(max_digits=18, decimal_places=6, allow_null=True)
    unit = serializers.CharField()


class RecipeStockItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.CharField()
    units = serializers.ListField(child=serializers.CharField())
    average_cost = serializers.DecimalField(max_digits=18, decimal_places=6, allow_null=True)
    active = serializers.BooleanField()


class DishRecipeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    category_name = serializers.CharField()
    version = serializers.IntegerField()
    lines = RecipeLineSerializer(many=True)
    price_ht = serializers.CharField(allow_null=True)
    cost = serializers.CharField(allow_null=True)
    # Faux : un ingrédient n'a encore aucun coût.
    complete = serializers.BooleanField()
    margin = serializers.CharField(allow_null=True)
    # Coût matière en pourcentage du prix hors taxes.
    ratio = serializers.CharField(allow_null=True)


class OptionRecipeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    group_name = serializers.CharField()
    removal = serializers.BooleanField()
    version = serializers.IntegerField()  # Celle du groupe d'options.
    lines = RecipeLineSerializer(many=True)
    cost = serializers.CharField(allow_null=True)
    complete = serializers.BooleanField()


class RecipeBookSerializer(serializers.Serializer):
    active = serializers.BooleanField()  # Faux : le module Stock n'est pas actif ici.
    currency = serializers.CharField()
    stock_items = RecipeStockItemSerializer(many=True)
    items = DishRecipeSerializer(many=True)
    options = OptionRecipeSerializer(many=True)


class RecipeLineInput(serializers.Serializer):
    stock_item_id = serializers.UUIDField()
    quantity = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True
    )
    unit = serializers.CharField(max_length=10, required=False, allow_blank=True)


class RecipeInput(serializers.Serializer):
    version = serializers.IntegerField()
    lines = RecipeLineInput(many=True, max_length=100)


@headers
class RecipeBookView(PosView):
    required = {"GET": "recipe.view"}

    @extend_schema(responses=RecipeBookSerializer)
    def get(self, request):
        return Response(RecipeBookSerializer(recipes.book(self.establishment_id)).data)


class RecipeView(PosView):
    required = {"PUT": "recipe.edit"}
    perform = None

    def owned(self, pk):
        return self.here().get(pk=pk)

    @extend_schema(request=RecipeInput, responses=RecipeBookSerializer)
    def put(self, request, pk):
        self.owned(pk)
        data = valid(RecipeInput, request)
        type(self).perform(pk, expected_version=data["version"], lines=data["lines"])
        return Response(RecipeBookSerializer(recipes.book(self.establishment_id)).data)


@headers
class ItemRecipeView(RecipeView):
    model = MenuItem
    perform = recipes.set_item


@headers
class OptionRecipeView(RecipeView):
    model = Option
    perform = recipes.set_option

    def owned(self, pk):
        return Option.objects.get(pk=pk, group__establishment_id=self.establishment_id)
