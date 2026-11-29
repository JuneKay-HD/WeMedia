# 平台能力核查

核查时间：2026-10-29。本文只记录公开官方资料，不代表本项目已有应用权限、账号授权或真实联调结果。

## 状态语义

- `SUPPORTED`：官方文档证明平台能力存在，仍须检查应用资质、scope、账号授权和内容类型。
- `BLOCKED`：能力可能需要定向资格/权限，本项目尚未取得，或账号类型不满足。
- `UNVERIFIED`：官方正文不可访问或证据不足，不能判定支持或不支持。
- `UNSUPPORTED`：在当前核验的公开官方能力范围内未提供，不排除另行定向合作。

运行注册表另将 `documented / app_approved / account_authorized / live_verified` 分开保存，禁止只用一个 SUPPORTED 字段放行发布。

## 总览与首版策略

| 平台 | 服务端发布 | 客户端交接 | 数据 | 当前项目策略 |
| --- | --- | --- | --- | --- |
| 小红书 | 普通笔记公开 API `UNSUPPORTED` | 官方移动/JS 分享 SDK 存在，需 AppKey/审核 | 普通笔记指标/受众公开 API `UNSUPPORTED` | 辅助导出、官方创作者入口、人工回填；不用电商 OAuth 代替创作者授权 |
| 微博 | 文本/长文、单图链接分享有官方依据；多图高级权限；视频定向且个人不可接入 | 官方移动/H5 SDK | 基础转评计数；视频播放/画像需商业权限 | C 阶段候选仅限已获应用权限的文本/链接/单图；视频/文章不伪装支持 |
| 抖音 | 视频 `video.create.bind` 定向权限，项目 `BLOCKED`；图文完整链路 `UNVERIFIED` | App/H5 投稿存在，需相应 scope | 投稿任务、粉丝画像均有独立权限，项目 `BLOCKED` | 已获 h5/aweme scope 才可客户端交接，否则辅助导出 |
| 知乎 | 本轮 `UNVERIFIED` | `UNVERIFIED` | `UNVERIFIED` | 纯人工复制/回填；不根据历史 Publisher 仓库编写接口 |
| B站 | 视频 ARC_BASE、专栏 ATC_BASE；企业入驻 | 客户端投稿为定向 biz_code，项目 `BLOCKED` | ARC_DATA 基础作品指标；公开受众画像 `UNSUPPORTED` | 有企业应用和授权后才可成为真实候选，否则辅助导出 |
| 快手 | 视频 `user_video_publish`，需用户 OAuth | 官方移动 SDK | `user_video_info` 的赞/评/观看；受众 `UNVERIFIED` | 有已获批 scope 后可成为真实候选，否则辅助导出 |

## 本项目发布确认页的当前边界

- 当前确认页只对抖音视频开放一键发布。路由要求本机发布器在线且已登记该抖音账号；发布器离线、非 public、会话预检失败或上游不支持时直接阻断并提示重试预检，不创建任务，也不回退 assisted/ZIP。其他平台/内容类型显示“暂不支持一键发布”。抖音视频一键发布固定为立即发布，不再提供排期；新建意图带非空排期会被拒绝。AI 声明通过 `sau douyin upload-video --declaration` 真实提交。
- 本机发布器可通过 loopback agent 完成一次性配对并自动启动领取循环；agent 只监听 `127.0.0.1`，校验 Origin、配对码和 JSON 请求体，令牌不回显，撤销后子进程停止、令牌失效。
- 本机发布器协议、租约、结果核验和 fake runner 已实现并测试；真实适配器固定 `dreammis/social-auto-upload` `v1.0.0-skills.2`（commit `3847fff`，MIT）并直接调用固定 `biliup`（MIT）避免运行时下载。后端适配器矩阵仍为 B站视频、抖音视频/图文、小红书视频/图文，但当前发布确认 UI 仅暴露抖音视频一键发布。**真实账号试点仍未完成**，不得在能力表中标为“本机可一键”。见 [本机发布器手册](local-publisher.md)。
- ZIP 多平台发布包已移除：下载 API、服务、前端入口和相关测试均已删除。历史 assisted Job 仍保留计划、审批、状态和人工回填，但不再生成发布包。
- assisted 条目仅保留历史兼容与人工回填；不再代表可下载的发布包。服务端 API 发布仍受企业资质、scope、账号授权和适配器未激活限制。
- API/扫码账号连接需要平台官方应用凭据、回调域名、OAuth/扫码会话、state/PKCE、token 刷新与撤销。当前没有这些凭据与接口实现，发布确认页会明确显示“未激活”，不得伪造扫码成功或授权状态。
- 需要真实服务端发布时，必须先提供目标平台应用资质与获批 scope、测试账号、回调地址和当时官方文档，再实现按 `(platform, mode)` 路由的 adapter 与核验查询；本地离线测试通过不等于平台发布通过。

## 小红书

### 官方来源

- [分享平台能力概览](https://agora.xiaohongshu.com/doc/ability)：第三方内容型/工具型应用向小红书客户端交接图文/视频。
- [Android SDK](https://agora.xiaohongshu.com/doc/android)、[iOS SDK](https://agora.xiaohongshu.com/doc/ios)、[HarmonyOS SDK](https://agora.xiaohongshu.com/doc/harmony)、[JS SDK](https://agora.xiaohongshu.com/doc/js)：应用审核、分享及回调；Android/HarmonyOS 文档为图文 1–18 张或单视频。
- [电商服务商授权](https://open.xiaohongshu.com/document/developer/file/342)、[商家自研授权](https://open.xiaohongshu.com/document/developer/file/341)：店铺 OAuth2，不是普通创作者笔记授权。
- [电商应用说明](https://open.xiaohongshu.com/document/developer/file/33)、[消息推送](https://open.xiaohongshu.com/document/developer/file/41)：店铺 API 权限包和商品/订单等事件，不是笔记发布与审核事件。
- [创作服务平台](https://creator.xiaohongshu.com/)：人工创作入口，不证明开放 API。

### 边界

分享成功回调只是客户端交接回执，不生成可核验的公开作品状态。公开电商 API 不包含普通笔记服务端发布、作品指标或受众数据。定向合作若存在，必须取得目标应用后台文档和权限后重新核验。

## 微博

### 官方来源

- [授权机制](https://open.weibo.com/wiki/%E6%8E%88%E6%9D%83%E6%9C%BA%E5%88%B6)、[authorize](https://open.weibo.com/wiki/Oauth2/authorize)、[access_token](https://open.weibo.com/wiki/Oauth2/access_token)、[Scope](https://open.weibo.com/wiki/Scope)：网页 Authorization Code、移动 SSO、state/scope；没有可臆造的通用 publish scope。
- [移动客户端接入](https://open.weibo.com/wiki/%E7%A7%BB%E5%8A%A8%E5%AE%A2%E6%88%B7%E7%AB%AF%E6%8E%A5%E5%85%A5)、[SDK 资源](https://open.weibo.com/wiki/SDK)：官方客户端/H5 分享，LinkCard/超话等有定向限制。
- [statuses/update](https://open.weibo.com/wiki/2/statuses/update)：文本/长文，同步返回微博对象。
- [statuses/share](https://open.weibo.com/wiki/2/statuses/share)：安全域链接和可选单图。
- [statuses/upload_url_text](https://open.weibo.com/wiki/2/statuses/upload_url_text)：最多 9 个已上传 pic_id，但属高级接口。
- [视频上传](https://open.weibo.com/wiki/Video/api)：政务、媒体、机构等定向接入，个人暂不能接入，详细协议需洽谈。
- [头条文章](https://open.weibo.com/wiki/Toutiao/api)：页面明确作废，禁止按历史示例接入。
- [statuses/show](https://open.weibo.com/wiki/2/statuses/show)、[statuses/count](https://open.weibo.com/wiki/2/statuses/count)：授权用户自己的微博及基础转评计数。
- [商业视频播放](https://open.weibo.com/wiki/C/2/videos/play_source/biz)、[商业视频画像](https://open.weibo.com/wiki/C/2/videos/demographics/biz)：七天窗口及商业权限。
- [订阅服务](https://open.weibo.com/wiki/%E8%AE%A2%E9%98%85%E6%9C%8D%E5%8A%A1%E6%89%8B%E5%86%8C)：商业长连接数据流，不是发布结果 Webhook。

### 边界

同步创建回执不等于分发或后续审核保证。普通接口未核实曝光、阅读、完播等完整指标。实际可用性、频次和应用审核级别仍需目标 AppKey/账号联调；本项目尚无凭据，真实能力为待激活。

## 抖音

### 官方来源

- [登录和授权](https://developer.open-douyin.com/docs/resource/zh-CN/dop/ability/opensdk/user-authorization/solution)、[授权码](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-permission/douyin-get-permission-code)：OAuth2、user_info、state 和 HTTPS 回调。
- [发布内容至抖音](https://developer.open-douyin.com/docs/resource/zh-CN/dop/ability/opensdk/content-management/share-and-publish-to-douyin)、[Android](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/sdk/mobile-app/share/android)、[H5](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/sdk/web-app/h5/share-to-h5)：图片/视频/混合内容客户端交接，aweme.share、h5.share、open.get.ticket 等权限。
- [上传视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/upload-video)、[创建视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create)：video.create.bind 定向权限，item_id/video_id 回执，创建后仍需审核。
- [图片上传](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-image-text/image-upload)：只证明上传，不证明完整图文发布闭环。
- [发布结果](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/search-video/video-share-result)、[Webhooks](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/webhooks/summarize)、[事件列表](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/webhooks/event-list)：share_id/create_video、签名与 Msg-Id 去重；不是通用审核状态机。
- [视频基础信息](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/posting-task/video-basic-info)、[投稿任务](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/posting-task/create-posting-task)：posting.behavior/task.posting.* 独立权限。
- [粉丝数据](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-management/fans-portrait-data/get-user-fans-data)：fans.data.bind、粉丝数大于 100、首次授权数据延迟。

### 边界

SDK/H5 投稿与服务端发布是不同链路，scope 不互换。未核实通用逐作品完整指标、服务端图文创建和面向所有 video.create.bind 投稿的审核进度查询。不得在代码中按旧接口补齐。

## 知乎

本次访问 [开放平台](https://open.zhihu.com/) 返回 HTTP 422，[创作中心](https://www.zhihu.com/creator) 和 [内容数据](https://www.zhihu.com/creator/analytics/content) 返回工具侧 403，官方限定搜索也未取得可用正文。OAuth、分享 SDK、服务端发布、回执、Webhook、指标和受众全部 `UNVERIFIED`，而非断言平台不支持。

旧设计提到的同步助手/Publisher 未取得本轮可核验的当前官方接入正文和项目定向资格，不能作为实现依据。首版仅提供人工辅助流程。

## B站

### 官方来源

- [开发者入驻](https://open.bilibili.com/doc/4/cbdcee3b-f57e-5c7b-cf27-83892fb811c4)：暂未开放个人开发者。
- [网页 OAuth](https://open.bilibili.com/doc/4/aac73b2e-4ff2-b75c-4c96-35ced865797b)、[账号授权](https://open.bilibili.com/doc/4/eaf0e2b5-bde9-b9a0-9be1-019bb455701c)：企业应用、code、state、access/refresh token、按获批 scope 授权。
- [上传预处理](https://open.bilibili.com/doc/4/0c532c6a-e6fb-0aff-8021-905ae2409095)、[视频提交](https://open.bilibili.com/doc/4/f7fc57dd-55a1-5cb1-cba4-61fb2994bf0f)：ARC_BASE，resource_id 受理回执。
- [单稿查询](https://open.bilibili.com/doc/4/d9554788-dcef-f139-6217-b487d41c3826)：审核状态、拒绝原因、发布时间和链接。
- [消息推送](https://open.bilibili.com/doc/4/b369a652-0e26-8ddb-74f0-20c74234fcd6)、[video_open](https://open.bilibili.com/doc/4/5f4b3ac2-a6b8-cc32-f13b-48e548f5a8ce)、[video_fail](https://open.bilibili.com/doc/4/bec4b752-37e3-0049-3a23-e85143d21797)：验签、重试和审核事件。
- [单视频数据](https://open.bilibili.com/doc/4/3f46ac2e-1318-3aa0-5548-0d9fd624d520)：ARC_DATA，播放、弹幕、评论、收藏、投币、分享、点赞。
- [文章提交](https://open.bilibili.com/doc/4/b14b77b6-8889-8c8b-2e83-17c5a4c550fb)：ATC_BASE 专栏能力。
- [用户数据](https://open.bilibili.com/doc/4/90936ab5-7c06-e24f-2ad0-0fd6e10c7386)：USER_DATA 只有关注/粉丝/过审稿件总数，不是画像。

### 边界

视频、文章、指标分权，提交受理不是公开可见。公开目录未核实动态/图文动态和受众画像。没有企业主体与应用权限时本项目为待激活，不应选作个人账号的默认真实平台。

## 快手

### 官方来源

- [应用注册](https://open.kuaishou.com/platformDocs/newGuide/login.html)、[快手登录](https://open.kuaishou.com/platformDocs/openAbility/kwaiLogin.html)、[网站应用](https://open.kuaishou.com/platformDocs/develop/web-app.html)：OAuth2 Authorization Code、用户令牌、scope。
- [iOS](https://open.kuaishou.com/platformDocs/develop/mobile-app/ios.html)、[Android](https://open.kuaishou.com/platformDocs/develop/mobile-app/android.html)、[HarmonyOS](https://open.kuaishou.com/platformDocs/develop/mobile-app/Harmony-OS.html)：客户端编辑/发布交接。
- [创建视频](https://open.kuaishou.com/platformDocs/openAbility/contentManagement/createAVideo.html)：user_video_publish，发起上传、上传、异步发布；保存 photo_id。
- [查询视频](https://open.kuaishou.com/platformDocs/openAbility/contentManagement/searchForVideos.html)：user_video_info，pending、like/comment/view_count；提交后须查询确认。
- [Webhook](https://open.kuaishou.com/platformDocs/openAbility/webHook/accessGuide.html)：验签、message_id、重复与乱序；公开事件目录未核实发布完成事件。
- [公开信息](https://open.kuaishou.com/platformDocs/openAbility/userInformation/publicInformation.html)：授权用户资料和粉丝/关注总数，不是受众画像。

### 边界

只核实服务端视频，未核实图文/纯文本服务端发布、发布 Webhook 和受众画像。user_video_publish 与 user_video_info 均需应用及用户授权。

## 待人工提供

任一真实平台联调前需要：目标应用类型及主体资质、后台已批准 scope 截图或导出、测试账号、回调地址、平台当前文档访问权限，以及用户明确指定的测试内容、发布时间和范围。密钥只能通过本地安全配置注入，不写入本文或日志。
