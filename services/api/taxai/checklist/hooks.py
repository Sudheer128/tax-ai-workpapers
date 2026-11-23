from taxai.checklist import service
from taxai.hooks import on


@on("engagement_created")
def seed_checklist(db, engagement):
    service.seed(db, engagement, actor_id=engagement.created_by)


@on("document_processed")
def mark_received(db, doc):
    service.refresh(db, doc.engagement_id)


@on("document_superseded")
def recheck(db, doc):
    service.refresh(db, doc.engagement_id)
