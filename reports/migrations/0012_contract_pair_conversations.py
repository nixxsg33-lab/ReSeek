from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


def delete_duplicate_conversations(apps, schema_editor):
    Conversation = apps.get_model('reports', 'Conversation')
    Conversation.objects.using(schema_editor.connection.alias).filter(
        Q(user_one_id__isnull=True)
        | Q(user_two_id__isnull=True)
    ).delete()


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('reports', '0011_pair_conversations'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(
            delete_duplicate_conversations,
            migrations.RunPython.noop,
        ),
        migrations.RemoveConstraint(
            model_name='chatacknowledgement',
            name='uniq_user_match_chat_ack',
        ),
        migrations.RemoveField(
            model_name='conversation',
            name='hidden_for_found_owner_at',
        ),
        migrations.RemoveField(
            model_name='conversation',
            name='hidden_for_lost_owner_at',
        ),
        migrations.RemoveField(
            model_name='conversation',
            name='match',
        ),
        migrations.AlterField(
            model_name='conversation',
            name='user_one',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='reseek_conversations_as_user_one',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name='conversation',
            name='user_two',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='reseek_conversations_as_user_two',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name='chatacknowledgement',
            name='conversation',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='acknowledgements',
                to='reports.conversation',
            ),
        ),
        migrations.RemoveField(
            model_name='chatacknowledgement',
            name='match',
        ),
        migrations.AlterField(
            model_name='notification',
            name='match',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='notifications',
                to='reports.potentialmatch',
            ),
        ),
        migrations.AlterField(
            model_name='chatmoderationreport',
            name='match',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='moderation_reports',
                to='reports.potentialmatch',
            ),
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(
                fields=('user_one', 'user_two'),
                name='uniq_reseek_conversation_user_pair',
            ),
        ),
        migrations.AddConstraint(
            model_name='chatacknowledgement',
            constraint=models.UniqueConstraint(
                fields=('user', 'conversation'),
                name='uniq_user_conversation_chat_ack',
            ),
        ),
        migrations.AddConstraint(
            model_name='notification',
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ('kind', 'new_message'),
                    ('read_at__isnull', True),
                ),
                fields=('recipient', 'conversation'),
                name='uniq_unread_message_notif_per_pair',
            ),
        ),
    ]
