export const publishIntent=value=>JSON.stringify(value);
export async function stablePlanKey(intent){const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(intent)));return 'ui-'+Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');}
export const stableBundleKey=stablePlanKey;
export const approvedAssets=assets=>assets.filter(a=>a.review_status==='approved'&&!a.is_mock&&a.lifecycle==='active').map(a=>a.id);
export const immediateDouyinTarget=(accountId,{visibility='public',aiDisclosure=false}={})=>({platform:'douyin',account_id:accountId,mode:'auto',visibility,ai_disclosure:Boolean(aiDisclosure),scheduled_at:null});

export async function prepareApproval(intent,{createVariant,approveVariant}){
 const variant=await createVariant(intent.task,{platform:intent.platform,content_kind:intent.content_kind,payload:intent.payload,asset_ids:intent.asset_ids});
 const approval=await approveVariant(variant.id,{account_id:intent.account,visibility:intent.visibility,ai_disclosure:intent.ai_disclosure,scheduled_at:intent.scheduled_at,schedule_timezone:'Asia/Shanghai'});
 return {variant,approval,fingerprint:publishIntent(intent)};
}
export async function submitPlan(intent,approved,createPlan){
 if(approved?.fingerprint!==publishIntent(intent))throw new Error('发布意图已变化，请重新审批');
 const target={variant_id:approved.variant.id,approval_id:approved.approval.id,account_id:intent.account,mode:intent.mode,scheduled_at:intent.scheduled_at};
 return createPlan({task_id:intent.task,targets:[target]},await stablePlanKey({task:intent.task,...target}));
}
