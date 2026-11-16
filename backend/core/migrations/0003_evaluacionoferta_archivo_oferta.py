from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_indices_busqueda_hibrida"),
    ]

    operations = [
        migrations.AddField(
            model_name="evaluacionoferta",
            name="archivo_oferta",
            field=models.FileField(blank=True, null=True, upload_to="ofertas/%Y/"),
        ),
    ]
