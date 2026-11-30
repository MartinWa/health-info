"""Version and per-domain row counts for the account the token names."""

from django.conf import settings
from django.utils import timezone
from ninja import Router

from records import models as M

from ..contract import envelope
from ..queries import user_of
from ..schemas import HealthOut

router = Router()


@router.get("/health", response=HealthOut)
def health(request):
    user = user_of(request)
    counts = {
        domain: model._default_manager.filter(user=user).count()
        for domain, model in M.DOMAIN_MODELS.items()
    }
    counts["doses"] = M.Dose._default_manager.filter(user=user).count()
    return {
        **envelope(),
        "status": "ok",
        "version": settings.APP_VERSION,
        "today": timezone.localdate(),
        "counts": counts,
    }
