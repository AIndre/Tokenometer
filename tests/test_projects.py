import unittest

from tokenometer.sources.projects import disambiguate, normalize_path, project_key, project_path


class ProjectKeyTest(unittest.TestCase):
    def test_windows_path_normalized(self):
        self.assertEqual(normalize_path("d:\\Work\\Projects\\x\\"), "D:/Work/Projects/x")
        self.assertEqual(project_key("D:\\Work\\X"), project_key("d:/work/x"))

    def test_worktree_maps_to_main_project(self):
        cwd = "D:\\Work\\Projects\\1.4_cam\\.claude\\worktrees\\session12\\src"
        self.assertEqual(project_path(cwd), "D:/Work/Projects/1.4_cam")

    def test_posix_paths_keep_case(self):
        self.assertEqual(project_key("/home/a/Proj/"), "/home/a/Proj")

    def test_root_stays(self):
        self.assertEqual(normalize_path("C:\\"), "C:/")

    def test_disambiguate(self):
        names = disambiguate(["D:/Web/app", "D:/Mobile/app", "D:/x/solo"])
        self.assertEqual(names["D:/Web/app"], "Web/app")
        self.assertEqual(names["D:/Mobile/app"], "Mobile/app")
        self.assertEqual(names["D:/x/solo"], "solo")


if __name__ == "__main__":
    unittest.main()
