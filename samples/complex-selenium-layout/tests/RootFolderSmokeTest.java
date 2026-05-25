import org.testng.annotations.Test;

public class RootFolderSmokeTest {
    private LoginPage loginPage = new LoginPage();

    @Test
    public void rootTestsFolderCanLogin() {
        loginPage.open();
        loginPage.enterUsername("qa.user");
        loginPage.enterPassword("secret");
        loginPage.clickLogin();
    }
}
