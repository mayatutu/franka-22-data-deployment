# 另一台已有 Client/Policy 的 Franka：22 项数据升级教程

版本：`franka22-continuous-portable-v1.0.1`，2026-12-04。

本包提供冻结源码、目标文件映射、三方合并、标定资源生成、备份安装、回滚、NUC 隔离构建和本地回归测试。适用 **已有正常 RoboColosseum Client/Policy、FR3、当前 0.085m 标称映射的 Robotiq、三路既有 UVC/ZED 校正链**。它升级数据功能，保留目标模型、凭据、控制参数和已有数据。

本包已经完成本地验证，不需要原作者电脑上的脚本。目标版本存在冲突时提供可编辑的合并结果并阻止安装；不会默默覆盖新功能。不同 Franka 型号、不同夹爪驱动或不同相机链不自动视为兼容。

所有工具均为本地文件操作：**不 SSH、不下载、不启动服务、不初始化机器人、不上传数据**。NUC 构建工具只编译/链接并检查 ELF，不运行生成的控制程序。正式停启控制链与实体验收由现场人员在维护窗口执行。

## 直接获取

```bash
git clone https://github.com/mayatutu/franka-22-data-deployment.git
cd franka-22-data-deployment
RELEASE="$(pwd)"
```

也可以从 [v1.0.1 Release](https://github.com/mayatutu/franka-22-data-deployment/releases/tag/v1.0.1) 下载已验证的 ZIP 和 `.sha256` 文件，下载不需要 Git；执行三方合并时仍需本机 Git。仓库通过 `.gitattributes` 保留校验字节，Windows 克隆也不转换换行。

**安装前请完整阅读下文。仓库公开不代表已对你的设备完成实体部署或验收。**

## 1. 版本和最终数据

本包是已上线连续版 `franka-30hz-physical-v2` 的可移植升级，加入新的本机夹爪证据校验。每侧 9 文件、A/B 共 18 文件，30Hz 数据网格、512×288 三路 MP4；每个 MP4 含对齐训练轨和原始连续轨。不是旧 100Hz 方案，也不包含未上线的 `franka-action-paired-v1` 切换。

```text
lerobot/
  data/chunk-000/file-000.parquet
  meta/info.json
  meta/stats.json
  meta/tasks.parquet
  meta/colosseum.json
  meta/episodes/chunk-000/file-000.parquet
  videos/observation.images.head_image/chunk-000/file-000.mp4
  videos/observation.images.left_image/chunk-000/file-000.mp4
  videos/observation.images.right_image/chunk-000/file-000.mp4
```

“22 项”不是文件数。具体记录内容如下：

| 项目 | 数据及位置 | 含义 |
|---|---|---|
| A1 | data `observation.state` | 7 关节 rad 加既有归一化夹爪状态 |
| A2 | `observation.joint_velocity` | 7 维 rad/s |
| A3 | `observation.eef_position` | FK 法兰位置，m |
| A4 | `observation.eef_orientation` | 法兰姿态 wxyz |
| A5 | `observation.gripper_width`、`gripper_reading` | 标称编码器宽度 m、归一化读数；与实际指面开口分别记录 |
| A6 | `action.gripper_command` | 实际提交的夹爪命令 |
| A7 | episode `roboeval/actions` | 原模型输出、policy 目标、提交命令、执行回执、身份 |
| A8 | head_image MP4 | 腕部图像 |
| A9 | `observation.joint_torque` | libfranka tau_J，7 维 Nm |
| A10 | `observation.external_joint_torque` | tau_ext_hat_filtered，7 维 Nm，滤波估计 |
| A11 | `observation.gripper_current` | Robotiq gCU，0.01 A/count，不是夹持力 |
| B1 | timestamp、索引、clock metadata | 来源时钟与接收时钟；不宣称曝光硬同步 |
| B2 | episode 推理事件 | 观测/请求/动作就绪时刻，含通信 |
| B3 | left_image、right_image MP4 | 两路场景相机 |
| B5 | episode 诊断与 lifecycle/operator 事件 | 真实错误与停止来源；未知类型保持 unknown |
| B6 | episode 标签、colosseum outcome | 原始评分、偏好、评语及明确的掉落/损坏/洒落标签 |
| C1 | setup arm_ids | 单臂标识 |
| C2 | setup/model_resources | URDF、控制限制、来源与哈希 |
| C3 | base_to_world | 单臂 world=base |
| C4 | gripper_calibration、aperture_evidence | 目标机实测开口与同步编码器读数 |
| C5 | camera_calibration | 本机出厂/SDK 内参、畸变、每台内部双目 R/T |
| C8 | task/run/model/校准元数据 | 实际模型/checkpoint/revision 及版本来源 |

排除 A12/A13、B4、C6/C7。C5 不要求相机到机器人/世界的安装外参，没有时保存 null，不编造矩阵。

连续版等待推理时的数据行引用最近成功的 policy 目标，不向机器人重复发动作；`action` 不等同于实际下发命令，后者另外保留。无成功动作、录制或导出不完整时拒绝完整包。不生成 raw_100hz 侧包和重复 capture_timestamp 列。

## 2. 解压、校验并记录目标环境

将整个压缩包复制到各相关主机；传输动作按现场授权执行。解压到新目录，不覆盖任何运行目录。以下均为 **Linux Bash** 示例，不能直接粘到 PowerShell。

```bash
RELEASE="$(pwd)"  # 在本仓库根目录，或已解压发布包根目录执行
cd "$RELEASE"
python3 verify_bundle.py  # 等价于 Linux sha256sum -c SHA256SUMS
python3 portable.py verify
WORK="$(mktemp -d "$HOME/franka22-upgrade.XXXXXX")"
chmod 700 "$WORK"
```

通过条件：全包校验通过，`verify` 返回 56 个 payload 文件。`SHA256SUMS` 也保护工具、模板和测试，不能只校验 payload。

先为本机建立变量文件；不同主机分别执行，不共用 WORK：

```bash
cp "$RELEASE/templates/target.env.example" "$WORK/target.env"
chmod 600 "$WORK/target.env"
# 用编辑器填写下表中属于本机的变量，然后加载；不要原样使用空值。
source "$WORK/target.env"
```

从正在使用的服务配置中填写实际值，不照抄原站点路径：

| 变量 | 目标值 |
|---|---|
| CLIENT_ROOT、CLIENT_PYTHON | Client 项目根目录（含 src）、其虚拟环境 Python |
| UI_ROOT、UI_PYTHON、UI_SERVICE | UI 源码目录、解释器、服务名 |
| DROID_PACKAGE | Client 端实际 droid 包目录（含 camera_utils） |
| ROBOT_CONFIG、STATION_CONFIG | 实际 robot.yaml、station.yaml |
| POLICY_ROOT、POLICY_PYTHON、POLICY_SERVICE | Policy 根目录、Python、服务名 |
| SITE_ASSETS | 新资源的最终绝对路径，例如本机专用 assets/roboeval-v1 |
| NUC_DROID、NUC_POLY_BUILD、NUC_PREFIX | NUC 容器中的 DROID 根、Polymetis build、已有工具链环境 |

服务为系统级时，后文 systemctl 去掉 `--user`。检查服务的 FragmentPath、WorkingDirectory、实际解释器和加载模块；不要分享带凭据的完整环境变量/配置。

在 Client 与 Policy 各自解释器中检查相关基础依赖：

```bash
"$CLIENT_PYTHON" "$RELEASE/check_environment.py" --role client --tests
"$POLICY_PYTHON" "$RELEASE/check_environment.py" --role policy
```

Client 需 Python≥3.10、numpy、PyArrow、Pillow、protobuf、PyYAML、httpx、websockets，以及 git、ffmpeg/ffprobe。脚本输出逐项兼容性。Policy 检查共享基础依赖，不替代已有模型 SDK 环境检查。测试使用 pytest 9（版本范围见 `requirements-test.txt`），不需要 pytest-asyncio。检查器还验证 FFmpeg 的 libx264 编码器。DROID 沿用目标已有的 OpenCV (`cv2`)、gym、zerorpc 等依赖；UI 沿用其原有环境。

缺依赖时先按目标项目锁定文件在独立候选环境准备 Client，再将 `CLIENT_PYTHON` 指向候选解释器。经现场允许下载后，可在**候选环境**执行 `"$CLIENT_PYTHON" -m pip install -r "$RELEASE/requirements-test.txt"` 添加测试工具，重新运行环境检查；不对运行环境无差别升级。仓库不携带 Python/FFmpeg/模型权重，这些来自目标已有环境。

可先用 Python≥3.10 和 Git 跑纯标准库演练：

```bash
python3 "$RELEASE/first_install_smoke.py" --report "$WORK/first-install-smoke.json"
```

它仅创建临时模拟目标，使用随仓库的旧基线、新文件及已扩展协议，执行公开 CLI 的映射、56 文件计划、目标测试组装、附加资源、安装及全哈希回滚；不会操作你的真实目录/服务。缺旧字节的 9 个文件用已扩展目标模拟，不代表任意旧版本都能自动合并。

## 3. 为目标程序生成安装方案，暂不改运行文件

在 Client 主机先阻止空变量，再生成映射：

```bash
: "${CLIENT_ROOT:?填写 Client 根目录}" "${CLIENT_PYTHON:?填写 Client 解释器}"
: "${UI_ROOT:?填写 UI 源码目录}" "${DROID_PACKAGE:?填写 droid 包目录}"
: "${ROBOT_CONFIG:?填写 robot.yaml}" "${SITE_ASSETS:?填写新资源最终目录}"
python3 "$RELEASE/portable.py" map-template --groups client,ui,droid \
  --root "client=$CLIENT_ROOT" --root "ui=$UI_ROOT" --root "droid=$DROID_PACKAGE" \
  --out "$WORK/client-map.json"
python3 "$RELEASE/portable.py" plan --map "$WORK/client-map.json" --out "$WORK/client-plan"
```

在 Policy 主机生成自己的 WORK 和映射：

```bash
: "${POLICY_ROOT:?填写 Policy 根目录}" "${POLICY_PYTHON:?填写 Policy 解释器}"
python3 "$RELEASE/portable.py" map-template --groups policy \
  --root "policy=$POLICY_ROOT" --out "$WORK/policy-map.json"
python3 "$RELEASE/portable.py" plan --map "$WORK/policy-map.json" --out "$WORK/policy-plan"
```

已有 VLA 本地模型还需其原始输出 producer：`plugins`（LingBot 适配）、`external`（LingBot/LAP/GR00T/G05/MolmoAct2）、`flux`。用 `map-template --groups plugins,external,flux` 生成映射，按本机实际模块位置填写；移除未安装/不使用模型对应的条目，并在部署记录写明这些模型未验收。映射中不要保留占位符。为这些条目生成 `model-plan`，与 Policy 配套安装。不能只装 Policy 就宣称所有本地模型都具有 A7 原始输出。

映射 key 是发布文件 ID，value 是**实际被加载的目标文件绝对路径**。根目录同名不表示模块已被加载；现有 editable install、PYTHONPATH 和模型启动器都需核对。工具拒绝符号链接路径，填写经检查的真实源路径，避免意外修改共享安装。

`plan` 会保存：

```text
client-plan/
  plan.json       # 每文件目标、原/新哈希、合并方法、状态；另列未选择项
  original/       # 只读时取得的目标源码快照
  staged/         # 待安装的合并结果
```

没有冲突时也应审阅 staged 与 original 的差异，尤其模型/凭据路径、执行语义、UI 入口和 protobuf。`git merge-file` 仅作本地三方文件合并，不创建分支、不提交、不联网。

### 遇到 conflict 怎么完成

38 个文件具有可供三方合并的旧基线，9 个是新增文件；另外 9 个历史文件缺少完整旧字节。后者在目标精确匹配已知 before/after 哈希时可直接准备，否则必须人工合并，工具不会猜测。

1. 查看 plan.json 对应的 `method`，对照目标 original、包内 payload 和可用的 base。
2. 在 WORK 中另存审核后的合并文件，保留目标已有功能。不要在运行目录编辑，也不要直接删冲突标记当作解决。
3. 记录审核结果：

```bash
python3 "$RELEASE/portable.py" resolve "$WORK/client-plan" \
  --path client/src/colosseum_client/evaluation.py --reviewed "$WORK/reviewed-evaluation.py"
```

4. `report` 必须返回空 `conflicts`。生成的 Python 文件需重新语法检查和离线回归。新增字段的 protobuf 与两端生成物保持一致；目标使用不同协议时须先解决协议合并，不强行覆盖。

```bash
python3 "$RELEASE/portable.py" report "$WORK/client-plan"
```

## 4. 准备本机 C4 夹爪和 C5 相机资源

### 4.1 夹爪：使用自己的测量，不复制源站点数值

先复制模板，后续所有编辑都在 WORK 中：

```bash
cp "$RELEASE/templates/aperture-evidence.example.json" "$WORK/aperture-evidence.json"
cp "$RELEASE/templates/cameras.input.example.json" "$WORK/cameras.input.json"
cp "$RELEASE/templates/site.input.example.json" "$WORK/site.input.json"
for role in head_image left_image right_image; do
  cp "$RELEASE/templates/sdk-camera.example.json" "$WORK/sdk-$role.json"
done
```

填写 `aperture-evidence.json`。需要本机 device_id、测量日期、量具/来源、单位 m、最小开口来源，以及至少两组**同一开口下的实际指面距离与软件 width 读数**。最大实际开口须在测量点中。

文件结构示例仅说明键，不提供可冒充本机证据的数值：

```json
{
  "device_id": "本机夹爪唯一标识",
  "units": "m",
  "measured_at": "实际测量日期",
  "instrument": "实际量具及记录来源",
  "min_width_m": 0,
  "minimum_source": "user_confirmed",
  "max_width_m": "填写实际全开距离，必须为数字",
  "installed_driver_max_width_m": 0.085,
  "paired_measurements": [
    {"actual_width_m": "实际距离数字", "native_width_m": "同步软件读数数字"},
    {"actual_width_m": "实际全开数字", "native_width_m": "同步软件读数数字"}
  ]
}
```

若尚无测量，需现场另行安全测量；本地工具不驱动夹爪。已有可信记录可直接整理成该文件。闭合 0 必须有本人确认或测量依据。本版仍支持现有 0.085m 标称 Robotiq 驱动映射，不修改控制参数。

生成器自动加入 `measured_points_v1`、证据 SHA256 和 `full_range_accuracy=not_validated`。实际值不再要求为旧机 85.5/43mm；不拟合外推，不将两点测量宣称为全量程校准。原格式读取兼容保留，但新格式禁止通过 `aperture_verified=true` 绕过校验。

### 4.2 相机：使用现有校正 NPZ 和本机 SDK 光学数据

本包沿用已运行的三路 UVC 校正链，输入为 1280×720 BGR，输出 512×288。先从当前驱动配置定位各相机 NPZ；其中应有 serial、pixel_order、map_x、map_y、K。不要重新标定或更换原驱动映射。

从对应相机的已有 SDK/工厂导出记录取得原始左右目 K、畸变以及 SDK 内部双目 R/T，按 `templates/sdk-camera.example.json` 整理。`T_m` 明确为米；若原 SDK 导出为毫米，只对平移除以 1000，R 不变。保持 SDK 原始左右目变换定义，不把它解释为相机到机器人坐标变换。记录真实来源；不得用单位矩阵代替未知 R。

SDK 数据字段对应：`CameraInformation.camera_configuration.calibration_parameters_raw.left_cam/right_cam` 的 `fx,fy,cx,cy` 组成 `[[fx,0,cx],[0,fy,cy],[0,0,1]]`，`disto` 对应畸变；`stereo_transform` 对应 R/T。使用 raw 参数，不混用 rectified 参数。依据：[Stereolabs 标定说明](https://docs.stereolabs.com/docs/development/zed-sdk/modules/camera/camera-calibration/)。SDK 标定配置通常位于 Linux `/usr/local/zed/settings/SN<serial>.conf`，但不同分辨率/畸变模型不能靠猜键手动拼矩阵；使用已有、分辨率匹配的 SDK 导出。若目标尚无光学证据，必须由现场按 SDK 流程另行采集，这部分是目标设备数据，不能由公开仓库或作者标定代替。

若已有完整 `camera-calibration-source.json`，可直接进入下一步；否则填写 `templates/cameras.input.example.json` 指向三台真实 NPZ 和 SDK JSON，再执行：

```bash
"$CLIENT_PYTHON" "$RELEASE/camera_assets.py" \
  --input "$WORK/cameras.input.json" --out "$WORK/camera-calibration-source.json"
```

工具不打开相机；检查三台身份不同、NPZ 身份与 SDK 相符、映射大小/类型/有限值、旋转矩阵、平移范围和单位，保存 K_source 与资源哈希。它检查证据一致性，不能证明人工输入的光学参数是真实测量。

### 4.3 生成完整 setup 和新的 robot.yaml

填写 `templates/site.input.example.json`：资源路径、三台序列号、**目标实际 runtime URDF、control-limits.yaml、七关节限制值及其来源含义**。相对资源路径相对 site.input.json 所在目录。腕部=head_image，场景=left_image/right_image。

```bash
"$CLIENT_PYTHON" "$RELEASE/site_config.py" generate \
  --input "$WORK/site.input.json" --out "$WORK/site-assets"
"$CLIENT_PYTHON" "$RELEASE/site_config.py" robot-config \
  --original "$ROBOT_CONFIG" --out "$WORK/robot.prepared.yaml" \
  --asset-setup "$WORK/site-assets/setup.json" --final-setup "$SITE_ASSETS/setup.json"
```

输出目录必须不存在。新配置文件包含原凭据，按私密文件保管，不上传；工具不打印凭据。它只合并 recording、roboeval_setup、skip_upload、三路 cameras、图像尺寸，保留 token、模型、adapter_config、control_hz、max_trial_steps、evaluation_dir 等原值。30Hz 录制不表示把控制频率改为 30Hz。

生成的安装外参为 null，setup 校验允许；离线几何 URDF 只用于数据描述，不覆盖控制器模型。将资源和配置加入**同一 Client 安装事务**：

```bash
for asset in "$WORK/site-assets/"*; do
  python3 "$RELEASE/portable.py" attach "$WORK/client-plan" \
    --source "$asset" --target "$SITE_ASSETS/$(basename "$asset")"
done
python3 "$RELEASE/portable.py" attach "$WORK/client-plan" \
  --source "$WORK/robot.prepared.yaml" --target "$ROBOT_CONFIG"
```

私密原件、暂存配置和备份位于 WORK，保持 0700。已有配置的权限/属主在安装时保留；新资源按 0600 安装，需由服务用户运行事务，或事先审核权限方案。

保留目标 station.yaml 的原 client_root、client_python、robot_config、robot_rpc 等值；特别确认 robot_rpc 指向本机控制 NUC，不依赖源站点默认地址。检查原 `adapter_config.camera_backend: uvc` 与绝对 `camera_config` 路径；该 YAML 中每项须有 `serial`、`/dev/v4l/by-path/...video-index0` 的 `device`、`identity_confirmed: true`、`calibration`（对应 NPZ 路径）、`calibration_sha256`。保留本机已确认的 USB 身份与控制配置，不换成作者的设备路径。本包已补齐 `droid/robot_env.py` 和 `droid/misc/server_interface.py` 的 UVC/RPC 前置实现，并纳入三方合并。

```bash
"$CLIENT_PYTHON" "$RELEASE/check_camera_config.py" \
  --robot-config "$WORK/robot.prepared.yaml" --setup "$WORK/site-assets/setup.json"
```

该检查只读 YAML/NPZ，不打开设备；它还核对采集端实际 NPZ 与 C5 证据使用同一字节。目标仅有 SDK/ZED 后端而没有本机 UVC 校正链时，尚不属于本教程的现有相机前提，不能把配置文字改成 uvc 就当完成迁移。

首次升级先用同步导出；后台导出是独立可选开关 `station.yaml: background_export_enabled: true`，不是 robot.yaml 字段。

## 5. NUC 是否需要升级，以及如何构建

仅上层 Client/Policy 不足以采集新增反馈。NUC 必须有 tau_J、tau_ext_hat_filtered、结构化诊断、gCU 电流、有效性和来源时间戳的完整链路。包内 `nuc/` 提供 7 个配套源码/协议文件；不会默认装入 Client 主机。

目标已具备相同反馈扩展且有其构建/反馈证据时，可保留；否则在 **NUC 容器内**按实际 `/app/droid` 等位置生成计划：

```bash
: "${NUC_DROID:?填写 NUC DROID 根}" "${NUC_POLY_BUILD:?填写已有 build}" "${NUC_PREFIX:?填写工具链环境}"
python3 "$RELEASE/portable.py" map-template --groups nuc \
  --root "nuc=$NUC_DROID" --out "$WORK/nuc-map.json"
python3 "$RELEASE/portable.py" plan --map "$WORK/nuc-map.json" --out "$WORK/nuc-plan"
```

先解决全部冲突。在控制维护窗口前可进行经现场许可的隔离编译；它会占用 CPU/内存，不启动机器人：

```bash
python3 "$RELEASE/nuc_build.py" prepare --plan "$WORK/nuc-plan" \
  --prefix "$NUC_PREFIX" --build "$NUC_POLY_BUILD" --compiler /usr/bin/c++ \
  --out "$WORK/nuc-build"
# 审阅 build-plan.json 中九条 argv、输入与输出路径后填写输出的摘要。
python3 "$RELEASE/nuc_build.py" build "$WORK/nuc-build" \
  --review-sha256 '<BUILD_PLAN_SHA256>'
```

准备器读取已有 CMake flags.make/link.txt，保留实际 ABI/库版本，将所有编译输出重定向到 WORK；校验 RPC service 定义未变，复用配套 gRPC 源，重新生成 protobuf C++/Python、对象、静态库和可执行文件。检查 ELF 与原基线不变，不运行 `franka_panda_client`，不执行 ldd。

若构建布局/服务定义不同会拒绝，按目标现有 Polymetis 构建流程处理，不能把其他机器的二进制复制过来。Windows 本地只验证了构建命令生成/拒绝规则，未冒充实际 NUC 编译成功。

构建 pass 后，以生成物更新计划：

```bash
python3 "$RELEASE/portable.py" resolve "$WORK/nuc-plan" \
  --path nuc/fairo/polymetis/polymetis/build/polymetis_pb2.py \
  --reviewed "$WORK/nuc-build/polymetis_pb2.py"
for artifact in franka_panda_client libgenerated_grpc_protos.a polymetis.pb.h polymetis.pb.cc; do
  python3 "$RELEASE/portable.py" attach "$WORK/nuc-plan" \
    --source "$WORK/nuc-build/$artifact" --target "$NUC_POLY_BUILD/$artifact"
done
```

NUC 的 DROID 服务解释器可能为 Python 3.8；`portable.py` 与 `nuc_build.py` 仅用兼容 Python 3.8 的标准库接口，已做 3.8 语法检查，本地行为测试使用 3.10。它们不替换服务解释器。检查生成 pb2 在 **实际 NUC 服务环境**可导入；不升级控制服务依赖来迁就安装器。Client 及其测试仍需 Python≥3.10。

只有在明确停用目标控制链后才安装 NUC 事务。控制服务名称/容器生命周期保留目标已有流程，不提供猜测的统一重启命令。

## 6. 安装前测试合并结果

先对包自身跑固定测试，再对目标合并结果跑同一套测试：

```bash
"$CLIENT_PYTHON" "$RELEASE/run_checks.py" --junit "$WORK/package-tests.xml"
"$CLIENT_PYTHON" "$RELEASE/run_checks.py" --client-root "$CLIENT_ROOT" \
  --ui-root "$UI_ROOT" --droid-package "$DROID_PACKAGE" \
  --plan "$WORK/client-plan" --setup "$WORK/site-assets/setup.json" \
  --junit "$WORK/target-merge-tests.xml"
```

目标模式必须提供 Client/UI/DROID 三个真实源码根和包含这三组全部文件的计划；漏项、错误目标路径或规划后源码变化会失败，不会拿 payload 自动补齐未选择文件。输出 reference_only_groups 表示 Policy/模型/NUC 仍只是包内参考代码，不能据此宣称其真实目标合并已验证。

测试在临时副本中加载代码，运行真实本地 Parquet/视频编码读回以及模拟设备/API，不连机器人/服务器；通常需数分钟。可以把 Policy 及模型计划的**无私密配置**暂存文件带到同一审查环境，重复 `--plan` 一并覆盖。不要传输带 robot.yaml 的整个 Client WORK。

`run_checks.py` 不证明模型权重加载、Linux 驱动编译或实体行为。合并后的服务本身还应执行目标已有离线测试。下面的静态 setup 检查可在测试生成的候选环境/安装后正式环境执行，禁止拿旧未升级模块假装测试新 schema：

```bash
"$CLIENT_PYTHON" - "$SITE_ASSETS/setup.json" <<'PY'
import sys
from colosseum_client.roboeval import load_setup
load_setup(sys.argv[1])
print("PASS: setup and target evidence; no device opened")
PY
```

本地验证记录见 `VALIDATION.md`。新模型、不同依赖版本、未知基线合并冲突必须在目标结果中明确记录。

## 7. 维护窗口正式安装

先确认：无评测、相机预览、未保存评分、导出/上传/排队任务；现场人员已保证机器人安全。源站点不参与停服。所有方案均 conflicts=[]，审核过最终差异，WORK 有足够磁盘空间。

1. 目标 UI/Client 正常停止，再停止目标 Policy；必要时按其现有规程停止 NUC 控制链。
2. 在每台对应主机、正确用户身份下，重新 report 并记下 **最新** review_sha256。
3. 先 NUC（若需要），再 Policy/模型，再 Client/UI/资源配置；每步核对回执。
4. NUC 按既有安全流程恢复；再启动 Policy，最后 UI。服务启动后不自动推理、预览或 reset。

```bash
# 在各自服务所属主机分别执行；不要在一台不存在该服务的机器上机械地跑全部行。
: "${UI_SERVICE:?填写目标 UI 服务名}"
systemctl --user stop "$UI_SERVICE"
: "${POLICY_SERVICE:?填写目标 Policy 服务名}"
systemctl --user stop "$POLICY_SERVICE"

python3 "$RELEASE/portable.py" report "$WORK/client-plan"
python3 "$RELEASE/portable.py" install "$WORK/client-plan" \
  --review-sha256 '<CURRENT_CLIENT_PLAN_SHA256>' --services-stopped

# Policy / model / NUC 事务分别使用其对应 plan 和摘要，同样先确认已停服。
systemctl --user start "$POLICY_SERVICE"
systemctl --user start "$UI_SERVICE"
```

`--services-stopped` 是操作员明确确认，工具本身不替你判断服务空闲。安装会再次核对目标原哈希、暂存哈希及发布清单，先备份全部旧文件，再逐文件原子替换、验哈希；中途失败自动尝试恢复。若同时有人改文件，拒绝覆盖并保留证据。跨主机不具备原子事务，后一个主机失败时需协调回滚前面已安装的主机。

每个 plan 会新增 `backup/`、`receipt.json`。重复 install 在同一已安装状态只核验并返回 already-installed；已回滚或中断的事务不能当新安装重复使用。进程意外断电可能保留 `.transaction-lock`：先确认没有原进程和其他操作者，再保留锁信息、按维护规程解除该锁，运行 rollback；不能盲删锁重新安装。

检查：服务 active 且加载正确目录、UI `/station` 可达、空闲无故障；模型列表、历史数据及配置仍在。随后运行 setup 静态检查。不要把 active 或 UI“已配置”当作 22 项实体验收。

## 8. 短程 A/B 和 22 项验收

现场受监督按原安全流程进行：先三路画面与反馈检查，再已验证模型的简单短程 A/B。保留 `skip_upload=true`，先只验本地。无需为验收强制跑满 800 步。

逐项确认：

- head/left/right 对应真实相机和序列号；输入 1280×720，交付 512×288。记录真实唯一帧间隔，平均 FPS 不足以证明无缺帧。
- NUC 返回位置/速度/两种力矩、法兰姿态、width/gCU、有效性和来源时间；缺数据不能补零。gCU 全零只说明本轮观测值，不证明动态响应已验证。
- A/B 分数、偏好和明确标签保存到各自 run，unknown 与 not_applicable 区分；未评论的事件不能自动写 false。
- 每侧恰好 9 文件，训练视频帧数与 data 行数一致，timestamp 为单调 30Hz；三路均包含两个轨道，但训练轨与连续轨不要求同帧数。
- A7 含 native 输出、checkpoint/revision、policy/command/receipt 关联；不能把处理后 action 改名原始输出。
- C4/C5 对应本机，原机标定未混入；来源不明的身份/版本保持明确未知。
- 导出前源数据因果检查、物理值/维度、PTS/解码、哈希和九文件读回通过；完成后才清理登记的临时源，保留回执。

本地视频检查示例，三路分别运行：

```bash
# DATASET 填已导出的某一侧 lerobot 目录绝对路径
: "${DATASET:?填写本次待验收数据目录}"
ffprobe -v error -count_frames -select_streams v \
  -show_entries stream=index,width,height,r_frame_rate,nb_read_frames -of json \
  "$DATASET/videos/observation.images.head_image/chunk-000/file-000.mp4"
```

当前连续版 capture age>200ms 拒绝，连续 gap>100ms 拒绝，100–200ms age 进入质量记录，状态 age>20ms 报告。不要为新机验收放宽阈值、复制帧或伪造时间。包外源证据清理后无法仅靠最终包重建全部源因果性，因此保留导出校验记录。

后台导出后续单独启用和验收：station.yaml 开关，只适用于 Franka 且 skip_upload=true；单 worker、最多两轮未完成，开轮至少 20GiB，录制期 2GiB 保护。验证实际 USB/录制与导出并行负载，合成测试不代替目标实时性。

上传同样单独授权：用原上传入口提交同一完整包，核对服务端 complete、run_id、帧数及 SHA256。失败不裁到 10000 帧、不重复提交评分；重试复用原字节。skip_upload 只跳过网络，不跳过本地校验/清理。

## 9. 故障处理和回滚

| 现象 | 首查 |
|---|---|
| conflict | original/base/payload 三方差异；审核解决后 resolve |
| 标定证据 hash 不符 | 证据是否在生成后修改；重新生成整个对应配置，不改哈希绕过 |
| 0.085 驱动映射不符 | 目标夹爪是否属于支持范围，不修改驱动强行适配 |
| NUC feedback invalid | 实际源码、proto、Python 生成物与 C++ 二进制是否配套 |
| native policy output absent | 所用模型 producer、两端协议和身份元数据 |
| 相机计数 0 / shape / age 拒绝 | 相机角色、原生尺寸、驱动时钟、USB/编码队列 |
| 评分成功但无包 | 后端导出状态与磁盘/失败记录，不只看 UI 刷新 |
| install 目标哈希变化 | 有并发修改，重新审查生成新 plan，不删除保护 |
| 回滚拒绝 | 当前文件或备份被改动，先保留证据协调，不强制覆盖 |

正常回滚：停止 UI/Client、Policy 和必要的控制链；保留所有新录制数据和待完成任务，在每台对应主机执行：

```bash
python3 "$RELEASE/portable.py" rollback "$WORK/client-plan" --services-stopped
# 对已安装的 policy-plan / model-plan / nuc-plan 分别执行同一命令。
```

工具先验证所有当前文件和备份；原文件恢复字节、权限/属主，新增文件移入 `quarantine/` 而非删除。它不恢复服务、不删除数据、不重置机器人。按 NUC既有流程→Policy→UI 顺序恢复，检查旧加载路径和配置。

新视频源可能需要新版导出器才能完成导出：保留本次发布包和兼容环境处理待完成数据。代码回滚不转换数据格式，不得删除源文件来解除提交门禁。

## 10. 验收记录

保存：发布 SHA256、所有映射与 plan 摘要、实际 before/after 哈希、目标 C4/C5 来源、测试 XML、NUC 构建结果（如需）、服务加载路径、短程 A/B 两侧 18 文件与逐项读回、剩余未验证的物理精度/电流动态/安全事件分类，以及上传开启时的服务端回执。

本地发布包已完成准备及验证；**没有部署到任何机器人**。这意味着可以按本教程在目标基线上准备、审查、测试和执行升级，不意味着所有未知基线自动无冲突，也不意味着已验证目标硬件或每个模型。
