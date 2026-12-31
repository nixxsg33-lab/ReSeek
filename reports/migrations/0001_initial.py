# Initial integrated ReSeek schema.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='Report', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('kind', models.CharField(choices=[('lost','Lost'),('found','Found')], max_length=5)),
            ('item_name', models.CharField(max_length=120)), ('category', models.CharField(max_length=80)),
            ('description', models.TextField()), ('colour', models.CharField(blank=True,max_length=60)),
            ('brand', models.CharField(blank=True,max_length=80)), ('event_date', models.DateField(blank=True,null=True)),
            ('date_is_approximate', models.BooleanField(default=False)), ('country', models.CharField(blank=True,default='India',max_length=80)),
            ('state', models.CharField(blank=True,max_length=100)), ('district', models.CharField(blank=True,max_length=100)),
            ('city', models.CharField(blank=True,max_length=100)), ('area', models.CharField(blank=True,max_length=120)),
            ('landmark', models.CharField(blank=True,max_length=160)), ('additional_location_details', models.TextField(blank=True)),
            ('status', models.CharField(choices=[('open','Open'),('returned','Returned'),('closed','Closed')],default='open',max_length=10)),
            ('created_at', models.DateTimeField(auto_now_add=True)), ('updated_at', models.DateTimeField(auto_now=True)),
            ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='reports',to=settings.AUTH_USER_MODEL)),
        ], options={'ordering':['-created_at']}),
        migrations.CreateModel(name='ReportPhoto', fields=[
            ('id', models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('image',models.ImageField(upload_to='reports/%Y/%m/')),('uploaded_at',models.DateTimeField(auto_now_add=True)),
            ('report',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='photos',to='reports.report')),
        ]),
        migrations.CreateModel(name='ReportEmbedding', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('modality',models.CharField(choices=[('text','Text'),('image','Image')],max_length=10)),
            ('model_name',models.CharField(max_length=100)),('vector',models.JSONField()),('content_hash',models.CharField(blank=True,max_length=64)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('photo',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.CASCADE,related_name='embeddings',to='reports.reportphoto')),
            ('report',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='embeddings',to='reports.report')),
        ]),
        migrations.CreateModel(name='PotentialMatch', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('similarity_score',models.FloatField()),('individual_scores',models.JSONField(default=dict)),
            ('matched_details',models.JSONField(default=list)),('conflicting_details',models.JSONField(default=list)),
            ('missing_details',models.JSONField(default=list)),('warnings',models.JSONField(default=list)),
            ('status',models.CharField(default='potential_match',max_length=32)),('algorithm_version',models.CharField(default='1.0',max_length=32)),
            ('created_at',models.DateTimeField(auto_now_add=True)),('updated_at',models.DateTimeField(auto_now=True)),
            ('found_report',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='found_matches',to='reports.report')),
            ('lost_report',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='lost_matches',to='reports.report')),
        ], options={'ordering':['-similarity_score','-created_at']}),
        migrations.AddIndex(model_name='report',index=models.Index(fields=['kind','status','category'],name='reports_kind_status_cat_idx')),
        migrations.AddIndex(model_name='reportembedding',index=models.Index(fields=['report','modality'],name='embedding_report_mod_idx')),
        migrations.AddConstraint(model_name='reportembedding',constraint=models.UniqueConstraint(fields=('report','photo','modality','model_name'),name='uniq_report_embedding_source')),
        migrations.AddConstraint(model_name='potentialmatch',constraint=models.UniqueConstraint(fields=('lost_report','found_report'),name='uniq_lost_found_pair')),
    ]
