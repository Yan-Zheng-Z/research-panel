"""Industry API: 行业列表与详情（同花顺 + 东方财富），统一数据块格式。"""

from fastapi import APIRouter, Request

from panel.industry import service

router = APIRouter()


@router.get("/api/industry")
def industry_list(request: Request):
    return service.list_block(request.app.state.ctx)


@router.get("/api/industry/{name:path}")  # 行业名可能带 “/”
def industry_detail(name: str, request: Request):
    return service.detail(request.app.state.ctx, name)
