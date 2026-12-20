allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

val sharedBuildDir: Directory = rootProject.layout.buildDirectory.dir("../../build").get()
rootProject.layout.buildDirectory.value(sharedBuildDir)

subprojects {
    val subprojectBuildDir: Directory = sharedBuildDir.dir(project.name)
    project.layout.buildDirectory.value(subprojectBuildDir)
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
