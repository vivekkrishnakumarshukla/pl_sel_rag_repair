import org.testng.annotations.Test;

public class RootSmokeTest {
    private final LoginPage loginPage = new LoginPage();

    @Test
    public void rootLevelUserCanOpenLogin() {
        loginPage.open("https://example.test/login");
        loginPage.enterUsername("demo_user");
        loginPage.enterPassword("demo_password");
        loginPage.clickLogin();
    }
}
