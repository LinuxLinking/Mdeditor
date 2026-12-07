import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import 'file_io/recent_files.dart';
import 'l10n/app_localizations.dart';
import 'ui/editor_page.dart';
import 'ui/home_page.dart';
import 'ui/settings/theme_controller.dart';

class MdeditorApp extends StatelessWidget {
  const MdeditorApp({super.key, this.initialUri, this.navigatorKey});

  final Uri? initialUri;
  final GlobalKey<NavigatorState>? navigatorKey;

  @override
  Widget build(BuildContext context) {
    final themeController = context.watch<ThemeController>();
    return MaterialApp(
      navigatorKey: navigatorKey,
      title: 'Mdeditor',
      debugShowCheckedModeBanner: false,
      theme: _buildTheme(Brightness.light),
      darkTheme: _buildTheme(Brightness.dark),
      themeMode: themeController.flutterMode,
      localizationsDelegates: AppLocalizations.delegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) {
        return MediaQuery(
          data: MediaQuery.of(context).copyWith(
            textScaler: TextScaler.linear(themeController.scale.value),
          ),
          // 启动占位:Flutter 第一帧渲染一个与 Android splash 视觉一致的 teal 底 +
          // splash 图标,避免 splash 移除时 teal→surface 的底色跳变;首帧后淡出。
          child: _SystemUiStyleBinder(
            child: _SplashGate(child: child ?? const SizedBox.shrink()),
          ),
        );
      },
      home: initialUri == null
          ? const HomePage()
          : EditorPage(initialUri: initialUri, initialName: 'document.md'),
    );
  }

  ThemeData _buildTheme(Brightness brightness) {
    final colorScheme = ColorScheme.fromSeed(
      seedColor: Colors.teal,
      brightness: brightness,
    );
    return ThemeData(
      useMaterial3: true,
      colorScheme: colorScheme,
      visualDensity: VisualDensity.standard,
      appBarTheme: AppBarTheme(
        centerTitle: false,
        elevation: 0,
        scrolledUnderElevation: 1,
        backgroundColor: colorScheme.surface,
        foregroundColor: colorScheme.onSurface,
        // 让 AppBar 覆盖的区域始终使用与当前主题匹配的状态栏样式:
        // 浅色 → 浅底 + 深色图标;深色 → 深底 + 浅色图标。
        // 不显式指定时,Android 会沿用 Theme.Light/Theme.Black 的默认状态栏颜色
        // (常见为黑色),在 Android 15/16 的浅色系统模式下表现为顶部黑条。
        systemOverlayStyle: _systemUiOverlayStyle(colorScheme, brightness),
      ),
      inputDecorationTheme: const InputDecorationTheme(
        border: OutlineInputBorder(),
      ),
      listTileTheme: const ListTileThemeData(minLeadingWidth: 24),
      snackBarTheme: SnackBarThemeData(
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
    );
  }
}

/// 当前主题对应的系统栏样式。
///
/// 关键点:必须同时指定 `statusBarColor`(底色)与 `statusBarIconBrightness`
/// (图标明暗),否则 Android 会回退到主题默认状态栏 —— `Theme.Light` 默认是
/// 黑底白图标,在 Android 15/16 的白色系统模式下就成了"顶部状态栏一条黑"。
SystemUiOverlayStyle _systemUiOverlayStyle(
  ColorScheme colorScheme,
  Brightness brightness,
) {
  final isLight = brightness == Brightness.light;
  return SystemUiOverlayStyle(
    statusBarColor: colorScheme.surface,
    statusBarIconBrightness: isLight ? Brightness.dark : Brightness.light,
    // 仅 iOS 生效,和图标亮度相反。
    statusBarBrightness: isLight ? Brightness.light : Brightness.dark,
    systemNavigationBarColor: colorScheme.surface,
    systemNavigationBarIconBrightness:
        isLight ? Brightness.dark : Brightness.light,
    systemNavigationBarDividerColor: Colors.transparent,
  );
}

/// 把 App 内主题(浅色/深色/跟随系统)同步到 Android 系统栏。
///
/// MaterialApp 的页面都带 AppBar,但 AppBar 只在自身覆盖时应用
/// [AppBarTheme.systemOverlayStyle];首帧、对话框、以及主题切换的瞬间仍需要
/// 全局样式兜底,因此这里在根节点再同步一次,并用 [AnnotatedRegion] 让
/// Flutter 保持该样式。
class _SystemUiStyleBinder extends StatefulWidget {
  const _SystemUiStyleBinder({required this.child});

  final Widget child;

  @override
  State<_SystemUiStyleBinder> createState() => _SystemUiStyleBinderState();
}

class _SystemUiStyleBinderState extends State<_SystemUiStyleBinder> {
  Brightness? _applied;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final theme = Theme.of(context);
    if (theme.brightness == _applied) return;
    _applied = theme.brightness;
    SystemChrome.setSystemUIOverlayStyle(
      _systemUiOverlayStyle(theme.colorScheme, theme.brightness),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: _systemUiOverlayStyle(theme.colorScheme, theme.brightness),
      child: widget.child,
    );
  }
}

/// 冷启动占位层。在 Flutter 第一帧渲染一个与 Android splash 屏视觉一致的
/// teal 底 + splash 标志,使 Android 系统 splash 移除后不会直接露出 surface
/// (近白/近深)造成"闪进";首帧渲染后再淡出,露出真实 UI。
///
/// 占位层包在 [MaterialApp.builder] 里,位于 Navigator 之上,因此能盖住所有路由。
/// 淡出完成后 [IgnorePointer] 保证它不拦截交互。
class _SplashGate extends StatefulWidget {
  const _SplashGate({required this.child});

  final Widget child;

  @override
  State<_SplashGate> createState() => _SplashGateState();
}

class _SplashGateState extends State<_SplashGate> {
  bool _show = true;

  @override
  void initState() {
    super.initState();
    // 等真实 UI 至少渲染一帧,再开始淡出——保证从 Android splash 无缝衔接到
    // Flutter 占位,再从占位淡出到真实 UI,中间没有空白/跳变帧。
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      Future<void>.delayed(const Duration(milliseconds: 150), () {
        if (mounted) setState(() => _show = false);
      });
    });
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    // 与 android values/colors.xml 的 launch_bg 完全一致。
    final Color bg =
        isDark ? const Color(0xFF075F5A) : const Color(0xFF0B8F87);
    return Stack(
      fit: StackFit.expand,
      children: [
        widget.child,
        AnimatedOpacity(
          opacity: _show ? 1.0 : 0.0,
          duration: const Duration(milliseconds: 350),
          curve: Curves.easeOut,
          child: IgnorePointer(
            child: ColoredBox(
              color: bg,
              child: const Center(
                child: SizedBox(
                  width: 96,
                  height: 96,
                  child: CustomPaint(painter: _SplashMarkPainter()),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

/// 绘制 splash_mark.xml 的同一组 path(96 viewport,已缩进 Android 12 splash
/// 安全区)。用 CustomPainter 手画,避免引入 flutter_svg 依赖。
class _SplashMarkPainter extends CustomPainter {
  const _SplashMarkPainter();

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 96, size.height / 96);
    final paint = Paint()..style = PaintingStyle.fill;

    paint.color = const Color(0xFFFFFFFF);
    final Path page = Path()
      ..moveTo(30, 22)
      ..cubicTo(30, 19.8, 31.8, 18, 34, 18)
      ..lineTo(57, 18)
      ..lineTo(66, 27)
      ..lineTo(66, 74)
      ..cubicTo(66, 76.2, 64.2, 78, 62, 78)
      ..lineTo(34, 78)
      ..cubicTo(31.8, 78, 30, 76.2, 30, 74)
      ..close();
    canvas.drawPath(page, paint);

    paint.color = const Color(0xFFB8E5E1);
    final Path fold = Path()
      ..moveTo(57, 18)
      ..lineTo(57, 24)
      ..cubicTo(57, 25.7, 58.3, 27, 60, 27)
      ..lineTo(66, 27)
      ..close();
    canvas.drawPath(fold, paint);

    paint.color = const Color(0xFF0B8F87);
    final Path caret = Path()
      ..moveTo(36, 38)
      ..lineTo(48, 50)
      ..lineTo(60, 38)
      ..lineTo(64, 42)
      ..lineTo(48, 58)
      ..lineTo(32, 42)
      ..close();
    canvas.drawPath(caret, paint);

    paint.color = const Color(0xFF8ACFC9);
    final Path rule = Path()
      ..moveTo(36, 64)
      ..lineTo(60, 64)
      ..cubicTo(61.7, 64, 63, 65.3, 63, 67)
      ..cubicTo(63, 68.7, 61.7, 70, 60, 70)
      ..lineTo(36, 70)
      ..cubicTo(34.3, 70, 33, 68.7, 33, 67)
      ..cubicTo(33, 65.3, 34.3, 64, 36, 64)
      ..close();
    canvas.drawPath(rule, paint);

    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _SplashMarkPainter oldDelegate) => false;
}

class AppProviders extends StatelessWidget {
  const AppProviders({
    super.key,
    required this.recentFiles,
    required this.themeController,
    required this.child,
  });

  final RecentFiles recentFiles;
  final ThemeController themeController;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return MultiProvider(
      providers: [
        Provider<RecentFiles>.value(value: recentFiles),
        ChangeNotifierProvider<ThemeController>.value(value: themeController),
      ],
      child: child,
    );
  }
}
