from fastapi import APIRouter, Query
import disc_queue as queue

router = APIRouter(prefix="/disc-queue/api", tags=["disc queue"])

@router.get("")
def get_queue(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)):
    return queue.status(offset, limit)

@router.get("/available")
def available():
    return queue.availability()

@router.put("/enabled")
def enable(req: queue.QueueToggle):
    return queue.toggle(req.enabled)

@router.post("/batch")
def add(req: queue.QueueBatch):
    return {"ids": queue.add_batch(req)}

@router.post("/load-next")
async def load_next(req: queue.LoadNext):
    return await queue.load_next(req)

@router.post("/{entry_id}/first")
def first(entry_id: int):
    return queue.move_first(entry_id)

@router.post("/{entry_id}/skip")
def skip(entry_id: int):
    return queue.skip(entry_id)
