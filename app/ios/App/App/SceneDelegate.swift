import UIKit
import Capacitor

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }

        window = UIWindow(windowScene: windowScene)
        window?.rootViewController = SafeTopViewController()
        window?.makeKeyAndVisible()

        SceneDelegateProxy.shared.scene(scene, willConnectTo: session, options: connectionOptions)
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        SceneDelegateProxy.shared.scene(scene, openURLContexts: URLContexts)
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        SceneDelegateProxy.shared.scene(scene, continue: userActivity)
    }
}

// 웹 화면을 상태 표시줄(시계, 배터리) 아래에서 시작하게 한다. 웹 쪽 여백 계산과 상관없이 겹치지 않는다.
// 아래쪽은 화면 끝까지 쓰고, 홈 막대 여백은 웹의 env(safe-area-inset-bottom) 이 맡는다.
// 밀어서 뒤로 가기는 MainViewController(AppDelegate.swift) 가 켠다.
class SafeTopViewController: UIViewController {
    private let web = MainViewController()

    override func viewDidLoad() {
        super.viewDidLoad()
        // 상태 표시줄 띠의 바탕: 웹의 --frame 색(밝은 화면 #eceef0, 어두운 화면 #0f1012)
        // ponytail: 기기 설정의 밝기 모드를 따른다. 앱 안에서 따로 고른 모드까지 맞추려면 웹에서 값을 받아야 한다.
        view.backgroundColor = UIColor { $0.userInterfaceStyle == .dark
            ? UIColor(red: 0x0f / 255, green: 0x10 / 255, blue: 0x12 / 255, alpha: 1)
            : UIColor(red: 0xec / 255, green: 0xee / 255, blue: 0xf0 / 255, alpha: 1) }

        addChild(web)
        web.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(web.view)
        NSLayoutConstraint.activate([
            web.view.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            web.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            web.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            web.view.trailingAnchor.constraint(equalTo: view.trailingAnchor)
        ])
        web.didMove(toParent: self)
    }

    override var childForStatusBarStyle: UIViewController? { web }
    override var childForHomeIndicatorAutoHidden: UIViewController? { web }
    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { web.supportedInterfaceOrientations }
}
