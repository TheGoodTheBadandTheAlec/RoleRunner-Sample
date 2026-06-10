"""
Excerpt from production server/proxy.py — /v1/complete handler (billing + LLM path).

Shows: licence validation → credit reserve → harness call → refund on failure.
Omitted: full FastAPI app, wallet payments, settings endpoints, harness internals.
"""

# ... imports, models, guard, harness, optimizer (omitted) ...


def _completion_credit_cost(task: str, ai_quality_mode: str) -> float:
    costs = _credit_costs_for_mode(ai_quality_mode)
    return float(costs.get(task, 0.0) or 0.0)


@app.post("/v1/complete", response_model=CompletionResponse)
async def complete(
    req: CompletionRequest,
    request: Request,
    x_licence_key: str = Header(alias="X-Licence-Key", default=""),
):
    """Forward a completion request to DeepSeek V4 with cost optimization."""
    guard = get_security_guard()
    raw_body = await request.body()
    _validate_completion_contract(req)
    guard.check_request(
        request, x_licence_key,
        prompt=req.prompt, system=req.system, resume_context=req.resume_context,
        body=raw_body,
    )
    licence = validate_licence(x_licence_key, request)
    ensure_dev_pack(x_licence_key, enabled=(licence.get("payment_method") == "dev"))
    if not DEEPSEEK_API_KEY:
        raise HTTPException(status_code=500, detail="Server LLM key not configured")

    is_dev_licence = licence.get("payment_method") == "dev"
    settings = get_user_settings(x_licence_key)
    ai_quality_mode = _normalize_ai_quality_mode(
        settings.get("ai_quality_mode", AI_QUALITY_PRO)
    )
    credit_reserved = False
    reserved_credit_amount = 0.0
    if not is_dev_licence:
        reserved_credit_amount = _completion_credit_cost(req.task, ai_quality_mode)
        if reserved_credit_amount > 0:
            consume_credit(x_licence_key, amount=reserved_credit_amount)
            credit_reserved = True
        else:
            require_credit_or_recent_use(x_licence_key)

    _optimizer.record_call()
    stable_resume_context = _optimizer.normalize_prompt(req.resume_context)
    cache_namespace = _cache_namespace(x_licence_key, stable_resume_context)

    cached = _optimizer.get_cached(
        req.prompt,
        req.task,
        cache_namespace=cache_namespace,
    )
    if cached:
        safe_text = guard.sanitize_output(cached.response)
        return CompletionResponse(
            ok=True,
            text=safe_text,
            json_data=cached.json_data,
            model="cache",
            tokens_in=0,
            tokens_out=0,
        )

    task_prompt = _optimizer.normalize_prompt(req.prompt)
    if req.response_format == "json":
        task_prompt += "\n\nRespond with valid JSON only. No markdown, no explanation."

    try:
        harness_result = await _harness.execute(
            task=req.task,
            prompt=task_prompt,
            context={
                "system": SERVER_TASK_SYSTEMS[req.task],
                "resume_context": stable_resume_context,
            },
            model_override=model_for_task(req.task, ai_quality_mode=ai_quality_mode),
        )
    except Exception:
        if credit_reserved:
            try:
                refund_credit(x_licence_key, amount=reserved_credit_amount)
            except Exception as refund_exc:
                log.error(
                    f"[BILLING] CREDIT LEAK: refund failed for {x_licence_key[:8]}... "
                    f"task={req.task} error={refund_exc}"
                )
        raise

    result = CompletionResponse(
        ok=harness_result.ok,
        text=guard.sanitize_output(harness_result.text),
        json_data=harness_result.json_data,
        error=harness_result.error,
        model=harness_result.model_used,
        tokens_in=harness_result.tokens_in,
        tokens_out=harness_result.tokens_out,
    )
    _optimizer.record_task_usage(
        req.task,
        model=harness_result.model_used,
        tokens_in=harness_result.tokens_in,
        tokens_out=harness_result.tokens_out,
        ok=harness_result.ok,
    )

    if result.ok:
        _optimizer.cache_response(
            req.prompt,
            req.task,
            result.text,
            result.json_data,
            cache_namespace=cache_namespace,
        )

    if credit_reserved and not result.ok:
        try:
            refund_credit(x_licence_key, amount=reserved_credit_amount)
        except Exception as refund_exc:
            log.error(
                f"[BILLING] CREDIT LEAK: refund failed for {x_licence_key[:8]}... "
                f"task={req.task} error={refund_exc}"
            )

    return result
