import java.io.File

// 国内镜像在 GitHub Actions 等海外环境可能返回 5xx（实测 storage.flutter-io.cn 522），
// Gradle 遇到 5xx 会直接中断依赖解析。CI 环境（CI=true）自动切回官方源，
// 本地开发仍默认走国内镜像加速。
val useChinaMirror = System.getenv("CI").isNullOrEmpty()

allprojects {
    repositories {
        if (useChinaMirror) {
            maven { url = uri("https://storage.flutter-io.cn/download.flutter.io") }
        } else {
            maven { url = uri("https://storage.googleapis.com/download.flutter.io") }
        }
        google()
        mavenCentral()
    }
}

// 目录围栏:构建产物必须落在项目根内。
// 锚定当前项目根(android 的上级), 不用 "../../build" 这类相对跳数 —— 跳数会随工程
// 位置漂移, 曾把 release 产物写到项目外的同名旧目录。
val projectRoot: File = rootProject.layout.projectDirectory.dir("..").asFile.canonicalFile

fun assertInsideProjectRoot(dir: File) {
    require(dir.canonicalFile.toPath().startsWith(projectRoot.toPath())) {
        "构建目录越出项目根: ${dir.canonicalPath} (项目根: ${projectRoot.canonicalPath})"
    }
}

val newBuildDir: Directory = rootProject.layout.projectDirectory.dir("../build")
assertInsideProjectRoot(newBuildDir.asFile)
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    assertInsideProjectRoot(newSubprojectBuildDir.asFile)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
