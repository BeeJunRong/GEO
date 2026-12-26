"""操作日志里每种操作的中文说法，给「设置 › 操作日志」用。加了新的操作要在这里补一条，tests/test_history.py 会查漏。"""
from __future__ import annotations

# 分组 -> {操作: 说法}
GROUPS: dict[str, dict[str, str]] = {
    "问题": {"add_questions": "加了问题", "generate_questions": "让 AI 出题", "confirm_questions": "问题定稿", "seed_questions": "导入示例题库", "question_layer_changed": "改了问题的类型",
           "questions_fixed": "更改固定题设置", "questions_grouped": "给问题归组", "template_used": "套用行业模板",
           "set_control_questions": "改了对照题", "delete_question": "删了问题", "delete_questions": "删了一批问题"},
    "采集": {"collection_cap": "调整采集月额度", "collect_start": "开始采集", "collect_pause": "暂停采集", "collect_resume": "继续采集", "collect_cancel": "取消采集", "collect_assist_input": "采集时远程输入", "answers_imported": "手动导入回答",
           "export_raw": "导出原始回答", "schedule_added": "加了定时计划", "schedule_on": "打开定时计划", "schedule_off": "关掉定时计划", "delete_schedule": "删了定时计划",
           "machine_added": "登记采集机", "machine_stopped": "停用采集机"},
    "打分和报告": {"create_internal_report": "重新打分并出报表", "create_client_report": "生成客户版报表", "create_period_report": "出了日周月报", "review_report": "审核或撤回报告", "delete_report": "删了报告",
              "create_comparison": "对比两轮", "review_comparison": "审核或撤回对比", "delete_comparison": "删了对比", "score_reviewed": "抽检打分", "contradiction_reviewed": "判了一条说错的",
              "share_created": "建了分享链接", "share_revoked": "收回分享链接", "gold_item_opened": "打开评测题", "gold_label_saved": "标了评测题"},
    "资料": {"fact_added": "加了事实", "fact_edited": "改了事实", "fact_confirmed": "确认事实", "facts_confirmed_all": "批量确认事实", "fact_reviewed": "复核事实", "fact_conflict_marked": "标出互相矛盾的事实",
           "fact_conflict_resolved": "处理了矛盾的事实", "fact_triples_edited": "改了事实的拆分", "fact_version_created": "存了一版事实", "facts_ai_extracted": "AI 从文件里抽事实", "facts_ai_reviewed": "AI 预审事实",
           "document_imported": "导入文件", "delete_fact": "删了事实", "delete_document": "删了文件", "checklist_asked": "把缺的资料记进清单", "evidence_imported": "导入客户填的资料", "evidence_rewrite": "资料补齐后重写稿",
           "delete_pending_fact": "删了缺的资料"},
    "稿件": {"diagnose": "做诊断", "special_confirmed": "确认专项诊断", "special_rejected": "不做专项诊断", "gap_cause_checked": "查没被引用的原因", "gap_cause_reviewed": "判了原因对不对", "content_generated": "写稿", "content_patched": "改页面里的一段", "draft_edited": "改了稿", "draft_pictures": "换了稿子的配图", "draft_exported": "导出稿子", "draft_reviewed": "审稿", "hub_saved": "改了专题", "hub_checked": "看过专题", "recipe_saved": "存了一版写稿要求", "recipe_used": "换了写稿要求", "recipe_tried": "试写",
           "delete_draft": "删了稿", "site_profile_changed": "改了网站资料", "site_deploy_checked": "查官网部署", "site_checked": "检查官网", "site_visits_imported": "导入官网访问日志"},
    "发布": {"channel_account_added": "加了渠道账号", "channel_account_updated": "改了渠道账号", "channel_account_enabled": "启用渠道账号", "channel_account_stopped": "停用渠道账号", "publish_info_saved": "选了广告和 AI 标识",
           "publish_task_created": "建了发布任务", "publish_rescheduled": "改了发的日子", "publish_sent": "系统发出去了", "publish_result": "填了发布结果", "publish_withdrawn": "撤下发过的文章", "stale_article_kept": "看过资料变了的文章，不用改", "publish_registered": "登记发出去的文章",
           "publish_questions_set": "改了文章对应的问题", "delete_publish": "删了投放登记",
           "link_added": "加了链接", "link_updated": "改了链接", "link_deleted": "删了链接", "link_checked": "查链接能不能打开", "links_collected": "收集官网链接",
           "picture_added": "加了图片", "picture_updated": "改了图片的说明", "picture_deleted": "删了图片",
           "helper_added": "连接浏览器助手", "helper_stopped": "停用浏览器助手"},
    "评论": {"comments_pasted": "粘贴评论", "comment_reply_edited": "改了回复", "comment_reply_clicked": "点了发送回复", "comment_reply_sent": "回复发出去了", "comment_result": "填了评论的结果", "reply_answer_added": "加了标准答案",
           "reply_answer_edited": "改了标准答案", "reply_answer_reviewed": "审了标准答案", "reply_answer_stopped": "停用标准答案", "reply_settings_updated": "改了评论设置", "auto_reply_on": "打开自动回复", "auto_reply_stopped": "关掉自动回复",
           "post_auto_reply_resumed": "恢复自动回复", "reply_on_duty": "今天值班"},
    "客户留言": {"lead_form_added": "建了留言表", "lead_form_changed": "改了留言表", "lead_form_deleted": "删了留言表", "lead_changed": "跟进了留言", "lead_erased": "抹掉了一条留言", "leads_exported": "导出留言"},
    "任务": {"task_created": "建了任务", "task_changed": "改了任务"},
    "品牌和设置": {"create_product": "新建品牌", "update_product": "改了品牌资料", "delete_product": "删了品牌", "purge_product": "彻底删除品牌", "rivals_saved": "改了竞品名单", "voice_saved": "改了说话的口气", "update_company": "改了公司名",
              "update_llm_settings": "改了模型接口", "notify_saved": "改了通知", "open_key_added": "建了对外接口的钥匙", "open_key_stopped": "停用对外接口的钥匙", "create_user": "开了账号", "update_user": "改了账号", "delete_user": "停用账号", "login_rate_limited": "密码输错太多次"},
}
NAMES = {k: v for g in GROUPS.values() for k, v in g.items()}
# 后面跟着集合名或类型的
PREFIXES = {"purge:": "彻底删除", "restore_": "从回收站恢复", "delete_product:": "跟着品牌一起删", "delete_document:": "跟着文件一起删", "soft_delete:": "删除", "cascade_soft_delete:": "一起删除"}


def name_of(action: str) -> str:
    return NAMES.get(action) or next((v for p, v in PREFIXES.items() if action.startswith(p)), action)
