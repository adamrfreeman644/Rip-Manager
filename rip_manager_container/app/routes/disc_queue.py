from fastapi import APIRouter, Query
import disc_queue as queue

router=APIRouter(prefix='/disc-queue/api',tags=['disc queue'])

@router.get('')
def get_queue(offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200)):
    return queue.status(offset,limit)

@router.put('/enabled')
def enable(req:queue.QueueToggle):
    return queue.toggle(req.enabled)

@router.post('/batch')
def add(req:queue.QueueBatch):
    return {'ids':queue.add_batch(req)}

@router.get('/{entry_id}/retry-check')
async def retry_check(entry_id:int):
    return await queue.retry_check(entry_id)

@router.post('/{entry_id}/confirm')
async def confirm(entry_id:int,req:queue.ConfirmDisc):
    return await queue.confirm(entry_id,req)

@router.post('/{entry_id}/release')
def release(entry_id:int):
    return queue.release(entry_id)

@router.post('/{entry_id}/skip')
def skip(entry_id:int):
    return queue.release(entry_id,True)

@router.post('/{entry_id}/first')
def first(entry_id:int):
    return queue.move_first(entry_id)

@router.post('/{entry_id}/resolve')
async def resolve(entry_id:int):
    return await queue.resolve_attention(entry_id)
