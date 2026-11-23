from taxai.billing import service
from taxai.hooks import on


@on("before_upload")
def enforce_plan_limit(c, engagement_id, n_files):
    service.check_upload(c.db, c.firm_id, n_files)


@on("document_processed")
def meter_document(db, doc):
    service.meter_document(db, doc)


@on("workpaper_status_changed")
def meter_workpaper(db, wp):
    service.meter_workpaper(db, wp)
