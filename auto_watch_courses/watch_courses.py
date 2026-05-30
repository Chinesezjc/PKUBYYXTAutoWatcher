"""
自动观看网课视频脚本 - 支持断点续看
"""
import json
import time
import os
import random
from datetime import datetime
import requests

from . import colors

SERVER_URL = "http://127.0.0.1:5000"
PROGRESS_FILE = "watch_progress.json"

VIDEO_CONTEXT_JS = r'''
    function findVideoContext(doc) {
        var videos = doc.querySelectorAll('video');
        if (videos.length > 0) {
            return { video: videos[0], doc: doc };
        }

        var frames = doc.querySelectorAll('iframe');
        for (var i = 0; i < frames.length; i++) {
            try {
                var frameDoc = frames[i].contentDocument ||
                    (frames[i].contentWindow && frames[i].contentWindow.document);
                if (frameDoc) {
                    var found = findVideoContext(frameDoc);
                    if (found) {
                        return found;
                    }
                }
            } catch (e) {
                // Cross-origin frames cannot be inspected from page JavaScript.
            }
        }

        return null;
    }
'''

def random_delay(min_sec=0.5, max_sec=2.0):
    """随机延迟，模拟人类操作"""
    delay = random.uniform(min_sec, max_sec)
    time.sleep(delay)

def format_time(seconds):
    """格式化时间显示"""
    if seconds < 60:
        return f"{seconds}秒"
    elif seconds < 3600:
        mins = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{mins}分{secs:02d}秒"
    else:
        hours = int(seconds // 3600)
        mins = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        return f"{hours}小时{mins:02d}分{secs:02d}秒"

def progress_bar(current, total, width=20):
    """生成进度条"""
    if total == 0:
        return '█' * width
    filled = int(width * current / total)
    bar = '█' * filled + '░' * (width - filled)
    percentage = int(current / total * 100) if total > 0 else 0
    return f"[{bar}] {percentage:>3}%"

class CourseWatcher:
    def __init__(self):
        self.progress = self.load_progress()
        self.video_start_time = None

    def load_progress(self):
        """加载观看进度"""
        if os.path.exists(PROGRESS_FILE):
            with open(PROGRESS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {
            'current_course': 0,
            'completed_courses': [],
            'last_update': None
        }

    def save_progress(self):
        """保存观看进度（静默保存）"""
        self.progress['last_update'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with open(PROGRESS_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.progress, f, ensure_ascii=False, indent=2)

    def send_command(self, cmd, params=None):
        """发送命令到服务器"""
        data = {'cmd': cmd}
        if params:
            data['params'] = params
        try:
            response = requests.post(f"{SERVER_URL}/execute", json=data, timeout=30)
            result = response.json()
            if not result.get('success'):
                colors.print_error(f"[错误] {result.get('error')}")
                return None
            return result
        except Exception as e:
            colors.print_error(f"[错误] 命令执行失败: {e}")
            return None

    def get_video_info(self):
        """获取当前页面或同源 iframe 内的视频状态"""
        result = self.send_command('execute_script', {
            'script': VIDEO_CONTEXT_JS + r'''
                var ctx = findVideoContext(document);
                var info = {
                    found: false,
                    readyState: document.readyState,
                    url: window.location.href,
                    title: document.title,
                    iframeCount: document.querySelectorAll('iframe').length,
                    bodyText: ((document.body && document.body.innerText) || '').slice(0, 200)
                };

                if (!ctx || !ctx.video) {
                    return info;
                }

                var video = ctx.video;
                return Object.assign(info, {
                    found: true,
                    duration: Number.isFinite(video.duration) ? video.duration : 0,
                    currentTime: video.currentTime || 0,
                    paused: video.paused,
                    videoReadyState: video.readyState,
                    inFrame: ctx.doc !== document
                });
            '''
        })

        if not result:
            return None
        return result.get('data', {}).get('result', {})

    def wait_for_video_info(self, timeout=60):
        """等待视频元素和时长加载完成"""
        colors.print_info("等待视频元素加载...")
        deadline = time.time() + timeout
        last_info = None

        while time.time() < deadline:
            info = self.get_video_info()
            if info:
                last_info = info
                if info.get('found') and info.get('duration', 0) > 0:
                    return info
            time.sleep(1.5)

        # 保存失败现场，便于下一次定位页面结构。
        self.send_command('sleep', {'seconds': 0})
        colors.print_error("✗ 未找到可播放的视频元素")
        if last_info:
            colors.print_info(
                f"页面状态: readyState={last_info.get('readyState')}, "
                f"iframe={last_info.get('iframeCount')}, url={last_info.get('url')}"
            )
        return None

    def play_video(self):
        """点击播放器按钮，找不到按钮时直接调用 video.play()"""
        # 浏览器常把 JS click/video.play() 视为非真实用户手势；先用 Selenium 点击主页面按钮。
        for selector in [
            '.xgplayer-start',
            '.xgplayer-play',
            '.xgplayer-icon-play',
            '.vjs-big-play-button',
            '.vjs-play-control',
            '.plyr__control[data-plyr="play"]',
            'button[aria-label*="播放"]',
            'button[title*="播放"]',
        ]:
            result = self.send_command('find', {'selector': selector})
            if result and result.get('data', {}).get('count', 0) > 0:
                click_result = self.send_command('click', {'index': 0})
                if click_result:
                    return click_result

        # iframe 或特殊播放器再退回到页面脚本处理。
        return self.send_command('execute_script', {
            'script': VIDEO_CONTEXT_JS + r'''
                var ctx = findVideoContext(document);
                if (!ctx || !ctx.video) {
                    return 'Video not found';
                }

                try {
                    Object.defineProperty(ctx.doc, 'hidden', {
                        get: function() { return false; },
                        configurable: true
                    });
                    Object.defineProperty(ctx.doc, 'visibilityState', {
                        get: function() { return 'visible'; },
                        configurable: true
                    });
                } catch (e) {}

                var startBtn = ctx.doc.querySelector(
                    '.xgplayer-start, .xgplayer-play, .xgplayer-icon-play, ' +
                    '.vjs-big-play-button, .vjs-play-control, ' +
                    '.plyr__control[data-plyr="play"], ' +
                    'button[aria-label*="播放"], button[title*="播放"]'
                );
                if (startBtn) {
                    startBtn.click();
                    return 'Clicked play button';
                }

                try {
                    ctx.video.play();
                    return 'Called video.play()';
                } catch (e) {
                    return 'Play failed: ' + e.message;
                }
            '''
        })

    def wait_for_viewer_ready(self, timeout=15):
        """等待课程窗口跳转到带参数的 viewer 页面，而不是空壳 /c/pc/viewer"""
        deadline = time.time() + timeout
        last_page = None

        while time.time() < deadline:
            page = self.send_command('page_info', {})
            if page:
                data = page.get('data', {})
                last_page = data
                url = data.get('url', '') or ''
                if 'section_guid=' in url or 'module_id=' in url or 'project_id=' in url:
                    return data

            info = self.get_video_info()
            if info and info.get('found'):
                return {
                    'url': info.get('url', ''),
                    'title': info.get('title', ''),
                    'source_length': None,
                }

            time.sleep(1)

        return last_page

    def get_course_list(self):
        """获取课程列表"""
        colors.print_step("正在获取课程列表...")

        # 点击课程目录标签
        result = self.send_command('execute_script', {
            'script': '''
                var tabs = document.querySelectorAll('.fwb_tab_item');
                if (tabs.length >= 2) {
                    tabs[1].click();
                    return 'Clicked catalog';
                }
                return 'Not found';
            '''
        })

        if not result:
            return []

        random_delay(1, 2)

        # 获取课程列表
        result = self.send_command('execute_script', {
            'script': r'''
                var nodes = document.querySelectorAll('.el-tree-node .el-tree-node__content');
                var courses = [];
                for (var i = 0; i < nodes.length; i++) {
                    var text = nodes[i].innerText || '';
                    var match = text.match(/(\d{2}:\d{2}:\d{2})/);
                    if (match) {
                        var title = text.replace(match[0], '').trim();
                        courses.push({
                            index: courses.length,
                            title: title,
                            duration: match[0],
                            nodeIndex: i
                        });
                    }
                }
                return courses;
            '''
        })

        if not result:
            return []

        courses = result.get('data', {}).get('result', [])
        colors.print_success(f"找到 {len(courses)} 个课程")

        return courses

    def watch_video(self, course, total_courses=None):
        """观看单个视频"""
        course_num = self.progress['current_course'] + 1
        total_label = total_courses if total_courses is not None else "?"
        colors.print_info(f"📺  开始观看第 {course_num}/{total_label} 讲")
        colors.print_info(f"📺  {course.get('title', '')}")
        colors.print_info(f"⏱️  视频时长: {course.get('duration', '')}")
        viewer_page = None
        for attempt in range(2):
            colors.print_info("正在打开视频..." if attempt == 0 else "正在重新打开视频...")
            result = self.send_command('execute_script', {
                'script': f'''
                    var nodes = document.querySelectorAll('.el-tree-node .el-tree-node__content');
                    if (nodes[{course['nodeIndex']}]) {{
                        nodes[{course['nodeIndex']}].click();
                        return 'Clicked';
                    }}
                    return 'Not found';
                '''
            })

            if not result:
                colors.print_error("✗ 点击视频失败")
                return False

            random_delay(0.5, 1.2)

            # 切换到视频播放窗口
            result = self.send_command('switch_window', {'index': -1})

            if not result:
                colors.print_error("✗ 切换窗口失败")
                return False

            random_delay(1, 2)

            viewer_page = self.wait_for_viewer_ready()
            viewer_url = (viewer_page or {}).get('url', '') or ''
            if 'section_guid=' in viewer_url or 'module_id=' in viewer_url or 'project_id=' in viewer_url:
                break

            video_probe = self.get_video_info()
            if video_probe and video_probe.get('found'):
                break

            colors.print_warning(f"课程页未加载完整，当前页面: {viewer_url or '未知'}")
            self.send_command('close_window', {})
            random_delay(0.8, 1.5)
        else:
            colors.print_error("✗ 视频页面未正确打开")
            return False

        # 获取视频信息
        video_info = self.wait_for_video_info()
        if not video_info:
            return False

        duration = video_info.get('duration', 0)
        colors.print_success(f"视频已就绪 (总时长: {format_time(duration)})")

        # 开始播放视频（使用JavaScript点击播放按钮，避免元素不可交互问题）
        if video_info.get('paused', True):
            self.play_video()
            random_delay(0.5, 1.5)

        # 启动保持活跃的定时器
        self.send_command('execute_script', {
            'script': VIDEO_CONTEXT_JS + r'''
                // 每5秒模拟一次用户活动
                if (window.keepActiveInterval) {
                    clearInterval(window.keepActiveInterval);
                }
                window.keepActiveInterval = setInterval(function() {
                    // 模拟鼠标移动
                    window.dispatchEvent(new MouseEvent('mousemove', {
                        bubbles: true,
                        clientX: Math.random() * 100,
                        clientY: Math.random() * 100
                    }));

                    // 触发页面可见性检查
                    try {
                        Object.defineProperty(document, 'hidden', {
                            get: function() { return false; },
                            configurable: true
                        });
                    } catch (e) {}

                    // 检查视频是否暂停，如果是则点击播放按钮
                    var ctx = findVideoContext(document);
                    if (ctx && ctx.video && ctx.video.paused) {
                        console.log('Video was paused, clicking play button...');
                        var startBtn = ctx.doc.querySelector(
                            '.xgplayer-start, .xgplayer-play, .xgplayer-icon-play, ' +
                            '.vjs-big-play-button, .vjs-play-control, ' +
                            '.plyr__control[data-plyr="play"], ' +
                            'button[aria-label*="播放"], button[title*="播放"]'
                        );
                        if (startBtn) {
                            startBtn.click();
                        } else {
                            try {
                                ctx.video.play();
                            } catch (e) {}
                        }
                    }
                }, 5000);

                return 'Keep alive enabled';
            '''
        })

        # 模拟观看 - 定期检查进度
        self.video_start_time = time.time()
        elapsed = 0
        base_check_interval = 30  # 基础检查间隔30秒
        total_seconds = int(duration)

        colors.print_info("▶️  开始播放（支持后台播放）")

        while elapsed < total_seconds:
            # 添加随机性，避免固定间隔
            check_interval = base_check_interval + random.uniform(-5, 5)
            time.sleep(check_interval)
            elapsed += check_interval

            # 检查播放进度
            result = self.send_command('execute_script', {
                'script': VIDEO_CONTEXT_JS + r'''
                    var ctx = findVideoContext(document);
                    if (ctx && ctx.video) {
                        return {
                            currentTime: ctx.video.currentTime || 0,
                            duration: Number.isFinite(ctx.video.duration) ? ctx.video.duration : 0,
                            paused: ctx.video.paused
                        };
                    }
                    return null;
                '''
            })

            if result:
                video_status = result.get('data', {}).get('result', {})
                if video_status:
                    current_time = int(video_status.get('currentTime', 0))
                    is_paused = video_status.get('paused', False)

                    # 如果视频暂停了，尝试继续播放
                    if is_paused:
                        self.play_video()

                    remaining = total_seconds - current_time

                    # \033[2K 清除整行，\r 退到行首，避免残影（宽度变化时也安全）
                    bar = progress_bar(current_time, total_seconds, width=20)
                    suffix = f" │ {format_time(current_time)}/{format_time(total_seconds)} 剩余:{format_time(remaining)}"
                    print(f"\033[2K\r {bar}{suffix}", end='', flush=True)

                    # 保存进度
                    self.save_progress()

                    # 检查是否播放完成
                    if remaining <= 5:
                        print()  # 结束进度条所在行
                        colors.print_success("视频播放完成")
                        break

        # 清理定时器和资源
        self.send_command('execute_script', {
            'script': '''
                // 清除保持活跃的定时器
                if (window.keepActiveInterval) {
                    clearInterval(window.keepActiveInterval);
                    window.keepActiveInterval = null;
                }
                return 'Cleaned up';
            '''
        })

        # 关闭视频窗口
        self.send_command('close_window', {})
        random_delay(0.8, 1.5)

        # 标记课程完成
        self.progress['current_course'] += 1
        course_id = f"course_{self.progress['current_course']}"
        if course_id not in self.progress['completed_courses']:
            self.progress['completed_courses'].append(course_id)

        self.save_progress()
        colors.print_success(f"第 {course_num} 讲观看完成！")

        return True

    def run(self):
        """主运行流程"""
        # 检查是否继续上次的进度
        start_course = self.progress['current_course']
        if start_course > 0:
            colors.print_info(f"断点续看模式：从第 {start_course + 1} 讲开始")
            colors.print_info(f"已完成 {len(self.progress.get('completed_courses', []))} 讲")

        try:
            # 获取课程列表
            courses = self.get_course_list()

            if not courses:
                colors.print_error("[错误] 未获取到课程列表")
                return

            # 从当前进度开始观看
            for i in range(start_course, len(courses)):
                success = self.watch_video(courses[i], len(courses))

                if not success:
                    colors.print_error(f"[错误] 第 {i+1} 讲观看失败")
                    break

                # 观看完成后等待一段时间再继续下一讲
                if i < len(courses) - 1:
                    colors.print_info("⏳  准备下一讲...")
                    random_delay(2, 4)

            # 检查是否全部完成
            if self.progress['current_course'] >= len(courses):
                colors.print_success("🎉  全部课程观看完成！")
                colors.print_success(f"完成课程数: {len(self.progress.get('completed_courses', []))} / {len(courses)}")

        except KeyboardInterrupt:
            print()
            colors.print_warning("用户手动中断")
            colors.print_info("进度已保存，下次可以继续")
            self.save_progress()
        except Exception as e:
            colors.print_error(f"[错误] 发生异常: {e}")
            import traceback
            traceback.print_exc()
            self.save_progress()

if __name__ == '__main__':
    colors.print_info("使用说明")
    colors.print_info("1️⃣  确保已经运行 login.py 完成登录")
    colors.print_info("2️⃣  确保服务器正在运行 (python selenium_server.py)")
    colors.print_info("3️⃣  运行此脚本开始自动观看")
    colors.print_info("4️⃣  按 Ctrl+C 可以随时中断，进度会自动保存")
    colors.print_info("5️⃣  下次运行会自动从上次的位置继续")

    watcher = CourseWatcher()
    watcher.run()
